//! 8 位 PNG 写入：按 64 行分带并行滤波和压缩，各带的压缩流用同步刷新接成一条 zlib 流。
//! 每行的滤波选法与 Pillow 相同，解出的像素与 Pillow 写的一致。

use std::fs::File;
use std::io::{self, BufWriter, Write};
use std::path::PathBuf;

use numpy::{PyReadonlyArray3, PyUntypedArrayMethods};
use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;
use rayon::prelude::*;
use zlib_rs::adler32::{adler32, adler32_combine};
use zlib_rs::crc32::crc32;
use zlib_rs::{Deflate, DeflateFlush, Status};

use crate::{cancellation::Cancellation, thread_pools};

const BAND_ROWS: usize = 64;

struct Band {
    packed: Vec<u8>,
    adler: u32,
    length: usize,
}

/// 取 HxWxC 第 y 行的前 channels 个通道。
fn gather(pixels: &[u8], width: usize, step: usize, channels: usize, y: usize, row: &mut [u8]) {
    let source = &pixels[y * width * step..(y + 1) * width * step];
    if step == channels {
        row.copy_from_slice(source);
    } else {
        for (pixel, out) in source.chunks_exact(step).zip(row.chunks_exact_mut(channels)) {
            out.copy_from_slice(&pixel[..channels]);
        }
    }
}

fn cost(value: u8) -> u64 {
    (value as i8).unsigned_abs() as u64
}

/// 一遍算出上、左、Paeth 三种残差和无滤波在内四种的代价，写入代价最小的一种；同分取先试的，
/// 试的顺序是无、上、左、Paeth，与 Pillow 相同。
fn filter_row(current: &[u8], above: &[u8], channels: usize, trials: &mut [Vec<u8>; 3], scan: &mut [u8]) {
    let [up, left, paeth] = trials;
    let mut costs = [0u64; 4];
    for x in 0..current.len() {
        let (a, b) = (current[x], above[x]);
        let (l, c) = if x >= channels { (current[x - channels], above[x - channels]) } else { (0, 0) };
        let (pa, pb, pc) = ((b as i16 - c as i16).abs(), (l as i16 - c as i16).abs(), (l as i16 + b as i16 - 2 * c as i16).abs());
        let predicted = if pa <= pb && pa <= pc { l } else if pb <= pc { b } else { c };
        up[x] = a.wrapping_sub(b);
        left[x] = a.wrapping_sub(l);
        paeth[x] = a.wrapping_sub(predicted);
        costs[0] += cost(a);
        costs[1] += cost(up[x]);
        costs[2] += cost(left[x]);
        costs[3] += cost(paeth[x]);
    }
    let mut best = 0;
    for index in 1..4 {
        if costs[index] < costs[best] { best = index; }
    }
    let (kind, data) = match best { 0 => (0, current), 1 => (2, &up[..]), 2 => (1, &left[..]), _ => (4, &paeth[..]) };
    scan[0] = kind;
    scan[1..].copy_from_slice(data);
}

fn deflate(data: &[u8], level: i32, last: bool) -> PyResult<Vec<u8>> {
    let mut stream = Deflate::new(level, false, 15);
    let mut out = vec![0u8; zlib_rs::compress_bound(data.len()) + 64];
    let flush = if last { DeflateFlush::Finish } else { DeflateFlush::SyncFlush };
    loop {
        let (read, written) = (stream.total_in() as usize, stream.total_out() as usize);
        let status = stream.compress(&data[read..], &mut out[written..], flush)
            .map_err(|error| PyRuntimeError::new_err(format!("PNG compression failed: {}", error.as_str())))?;
        let written = stream.total_out() as usize;
        let room = written < out.len();
        if status == Status::StreamEnd || !last && room && stream.total_in() as usize == data.len() {
            // 缓冲区按压缩上限分配，约为实际输出的 2.5 倍；收回多余容量，否则所有带攒到写盘前会多占几百 MB。
            out.truncate(written);
            out.shrink_to_fit();
            return Ok(out);
        }
        if room && status == Status::BufError {
            return Err(PyRuntimeError::new_err("PNG compression made no progress"));
        }
        if !room { out.resize(out.len() * 2, 0); }
    }
}

fn encode_band(pixels: &[u8], width: usize, height: usize, step: usize, channels: usize, top: usize,
        level: i32, cancel: &mut Cancellation) -> PyResult<Band> {
    cancel.check()?;
    let row = width * channels;
    let bottom = (top + BAND_ROWS).min(height);
    let mut above = vec![0u8; row];
    let mut current = vec![0u8; row];
    let mut trials = [vec![0u8; row], vec![0u8; row], vec![0u8; row]];
    let mut data = vec![0u8; (row + 1) * (bottom - top)];
    if top > 0 { gather(pixels, width, step, channels, top - 1, &mut above); }
    for (y, scan) in (top..bottom).zip(data.chunks_exact_mut(row + 1)) {
        gather(pixels, width, step, channels, y, &mut current);
        filter_row(&current, &above, channels, &mut trials, scan);
        std::mem::swap(&mut above, &mut current);
    }
    cancel.check()?;
    Ok(Band { packed: deflate(&data, level, bottom == height)?, adler: adler32(1, &data), length: data.len() })
}

fn chunk(out: &mut impl Write, kind: &[u8; 4], parts: &[&[u8]]) -> io::Result<()> {
    let length = u32::try_from(parts.iter().map(|part| part.len()).sum::<usize>())
        .map_err(|_| io::Error::other("PNG chunk too large"))?;
    out.write_all(&length.to_be_bytes())?;
    out.write_all(kind)?;
    let mut crc = crc32(0, kind);
    for part in parts {
        out.write_all(part)?;
        crc = crc32(crc, part);
    }
    out.write_all(&crc.to_be_bytes())
}

fn write_stream(out: &mut impl Write, width: usize, height: usize, channels: usize, level: i32, bands: &[Band]) -> io::Result<()> {
    out.write_all(b"\x89PNG\r\n\x1a\n")?;
    let mut header = [0u8; 13];
    header[..4].copy_from_slice(&(width as u32).to_be_bytes());
    header[4..8].copy_from_slice(&(height as u32).to_be_bytes());
    header[8] = 8;
    header[9] = if channels == 4 { 6 } else { 2 };
    chunk(out, b"IHDR", &[&header])?;
    // zlib 头的压缩级别标记与 zlib 本身的写法一致，只作提示，不影响解码。
    let zlib_header: [u8; 2] = [0x78, match level { 0 | 1 => 0x01, 2..=5 => 0x5e, 6 => 0x9c, _ => 0xda }];
    let mut adler = 1u32;
    for (index, band) in bands.iter().enumerate() {
        adler = adler32_combine(adler, band.adler, band.length as u64);
        let first: &[u8] = if index == 0 { &zlib_header } else { &[] };
        let trailer = adler.to_be_bytes();
        let last: &[u8] = if index + 1 == bands.len() { &trailer } else { &[] };
        chunk(out, b"IDAT", &[first, &band.packed, last])?;
    }
    chunk(out, b"IEND", &[])?;
    out.flush()
}

/// pixels 为 HxWxC 的连续 uint8，写出前 channels 个通道（3 为 RGB，4 为 RGBA）。
/// 给了 path 就写到该文件并返回 None，否则返回 PNG 字节。cancelled 返回真时抛出 InterruptedError，不留文件。
#[pyfunction]
#[pyo3(signature = (pixels, channels, *, path=None, level=6, threads=1, cancelled=None))]
pub fn png_write<'py>(py: Python<'py>, pixels: PyReadonlyArray3<'_, u8>, channels: usize, path: Option<PathBuf>,
        level: i32, threads: usize, cancelled: Option<Py<PyAny>>) -> PyResult<Option<Bound<'py, PyBytes>>> {
    let shape = pixels.shape();
    let (height, width, step) = (shape[0], shape[1], shape[2]);
    if !matches!(channels, 3 | 4) || channels > step || width == 0 || height == 0
        || width > i32::MAX as usize || height > i32::MAX as usize || !(0..=9).contains(&level) {
        return Err(PyValueError::new_err("Invalid PNG image or settings"));
    }
    let input = pixels.as_slice()?;
    let bands = py.allow_threads(|| thread_pools::install(Some(threads), || {
        let mut cancel = Cancellation::new(cancelled);
        let tops: Vec<_> = (0..height).step_by(BAND_ROWS).collect();
        let checks: Vec<_> = tops.iter().map(|_| cancel.fork()).collect();
        let bands = tops.into_par_iter().zip(checks)
            .map(|(top, mut check)| encode_band(input, width, height, step, channels, top, level, &mut check))
            .collect::<PyResult<Vec<_>>>()?;
        cancel.check()?;
        Ok::<_, PyErr>(bands)
    }))??;
    match path {
        Some(path) => {
            py.allow_threads(|| {
                let written = File::create(&path)
                    .and_then(|file| write_stream(&mut BufWriter::with_capacity(1 << 20, file), width, height, channels, level, &bands));
                if written.is_err() { let _ = std::fs::remove_file(&path); }
                written
            })?;
            Ok(None)
        }
        None => {
            let mut out = Vec::with_capacity(bands.iter().map(|band| band.packed.len() + 12).sum::<usize>() + 64);
            write_stream(&mut out, width, height, channels, level, &bands)?;
            Ok(Some(PyBytes::new_bound(py, &out)))
        }
    }
}
