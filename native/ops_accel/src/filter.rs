//! 滤镜节点的 CPU 内核。参数由 src/core/filters/pack.py 打包，与 shaders/filter.wgsl 读同一组下标。
use numpy::{PyReadonlyArray2, PyReadonlyArray3, PyReadonlyArray4, PyReadwriteArray3, PyUntypedArrayMethods};
use pyo3::prelude::*;
use rayon::prelude::*;

use crate::local_color::{check, Cancellation};
use crate::thread_pools;

pub const PACK_SIZE: usize = 24;
const BAND_ROWS: usize = 32;

#[inline]
fn encode(v: f32) -> f32 {
    if v <= 0.0031308 { v * 12.92 } else { 1.055 * v.powf(1.0 / 2.4) - 0.055 }
}

#[inline]
fn decode(v: f32) -> f32 {
    if v <= 0.04045 { v / 12.92 } else { ((v + 0.055) / 1.055).powf(2.4) }
}

#[inline]
fn luma(c: [f32; 3]) -> f32 {
    0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
}

struct Lut<'a> {
    table: &'a [f32],
    size: usize,
}

impl Lut<'_> {
    #[inline]
    fn at(&self, r: usize, g: usize, b: usize) -> [f32; 3] {
        let index = ((b * self.size + g) * self.size + r) * 3;
        [self.table[index], self.table[index + 1], self.table[index + 2]]
    }

    /// 四面体插值；c 已夹到 0–1。
    fn sample(&self, c: [f32; 3]) -> [f32; 3] {
        let last = (self.size - 1) as f32;
        let mut base = [0usize; 3];
        let mut f = [0f32; 3];
        for axis in 0..3 {
            let position = c[axis] * last;
            let index = (position.floor() as usize).min(self.size - 2);
            base[axis] = index;
            f[axis] = position - index as f32;
        }
        let [r, g, b] = base;
        let [fr, fg, fb] = f;
        let c000 = self.at(r, g, b);
        let c111 = self.at(r + 1, g + 1, b + 1);
        let (first, second, w1, w2, w3) = if fr > fg {
            if fg > fb { (self.at(r + 1, g, b), self.at(r + 1, g + 1, b), fr, fg, fb) }
            else if fr > fb { (self.at(r + 1, g, b), self.at(r + 1, g, b + 1), fr, fb, fg) }
            else { (self.at(r, g, b + 1), self.at(r + 1, g, b + 1), fb, fr, fg) }
        } else if fb > fg {
            (self.at(r, g, b + 1), self.at(r, g + 1, b + 1), fb, fg, fr)
        } else if fb > fr {
            (self.at(r, g + 1, b), self.at(r, g + 1, b + 1), fg, fb, fr)
        } else {
            (self.at(r, g + 1, b), self.at(r + 1, g + 1, b), fg, fr, fb)
        };
        std::array::from_fn(|k| c000[k] + w1 * (first[k] - c000[k]) + w2 * (second[k] - first[k]) + w3 * (c111[k] - second[k]))
    }
}

/// 逐点的调色部分：线性进、线性出。显示编码下依次查 LUT、色彩分级、褪色。
#[inline]
fn color(p: &[f32], lut: Option<&Lut<'_>>, grading: bool, linear: [f32; 3]) -> [f32; 3] {
    let mut e = linear.map(encode);
    if let Some(lut) = lut.filter(|_| p[0] > 0.0) {
        let clamped = e.map(|v| v.clamp(0.0, 1.0));
        let mapped = lut.sample(clamped);
        // 超出 0–1 的部分按亮度加回，三个通道加同一个数
        let over = luma([e[0] - clamped[0], e[1] - clamped[1], e[2] - clamped[2]]);
        e = std::array::from_fn(|k| e[k] + p[0] * (mapped[k] + over - e[k]));
    }
    if grading {
        // 亮度夹到 0–1 再取幂，三段权重 (1−t)²、2t(1−t)、t²
        let t = luma(e).clamp(0.0, 1.0);
        let t = if t > 0.0 { t.powf(p[10]) } else { 0.0 };
        let w = [(1.0 - t) * (1.0 - t), 2.0 * t * (1.0 - t), t * t];
        e = std::array::from_fn(|k| e[k] + w[0] * p[1 + k] + w[1] * p[4 + k] + w[2] * p[7 + k]);
    }
    if p[11] > 0.0 {
        e = e.map(|v| p[11] + v * (1.0 - p[11]));
    }
    e.map(decode)
}

/// 颗粒的整数哈希：一个 32 位值拆 4 个字节相加，减 510 再除以 510，均值为 0。常数与 filter.wgsl 相同。
#[inline]
fn hash(x: u32, y: u32) -> f32 {
    let mut h = x.wrapping_mul(0x8da6_b343) ^ y.wrapping_mul(0xd816_3841);
    h ^= h >> 16;
    h = h.wrapping_mul(0x7feb_352d);
    h ^= h >> 15;
    h = h.wrapping_mul(0x846c_a68b);
    h ^= h >> 16;
    let sum = (h & 255) + (h >> 8 & 255) + (h >> 16 & 255) + (h >> 24);
    (sum as f32 - 510.0) / 510.0
}

#[inline]
fn ease(t: f32) -> f32 {
    t * t * (3.0 - 2.0 * t)
}

/// 整幅坐标 (x, y)（像素中心）处的颗粒：格点取哈希，格内平滑插值，再除以四角权重平方和的开方。
/// inverse 是格子边长的倒数，乘法在显卡上也正确舍入，取整落在哪一格两边相同。
#[inline]
fn grain(x: f32, y: f32, inverse: f32) -> f32 {
    let (u, v) = (x * inverse, y * inverse);
    let (gx, gy) = (u.floor(), v.floor());
    let (wx, wy) = (ease(u - gx), ease(v - gy));
    let (ix, iy) = (gx as u32, gy as u32);
    let value = (1.0 - wx) * (1.0 - wy) * hash(ix, iy) + wx * (1.0 - wy) * hash(ix + 1, iy)
        + (1.0 - wx) * wy * hash(ix, iy + 1) + wx * wy * hash(ix + 1, iy + 1);
    value / (((1.0 - wx) * (1.0 - wx) + wx * wx) * ((1.0 - wy) * (1.0 - wy) + wy * wy)).sqrt()
}

/// 暗角和颗粒：c 是调色和柔光之后的线性值，x、y 是像素中心的整幅坐标。
#[inline]
fn finish(p: &[f32], frame: &Frame, x: f32, y: f32, mut c: [f32; 3]) -> [f32; 3] {
    if p[16] != 0.0 {
        // 暗角：离画面中心的距离按短边算，过了半径后在羽化宽度里平滑过渡，按曝光档数压暗或提亮
        let (dx, dy) = ((x - frame.center.0) * frame.inverse_short, (y - frame.center.1) * frame.inverse_short);
        let weight = ease((((dx * dx + dy * dy).sqrt() - p[17] * 0.5) / p[18]).clamp(0.0, 1.0));
        let gain = (weight * p[16]).exp2();
        c = c.map(|v| v * gain);
    }
    if p[19] > 0.0 {
        // 颗粒：显示编码下加，中间调最强
        let mut e = c.map(encode);
        let t = luma(e).clamp(0.0, 1.0);
        let n = grain(x, y, p[20]) * p[19] * 4.0 * t * (1.0 - t);
        e = e.map(|v| v + n);
        c = e.map(decode);
    }
    c
}

struct Frame {
    center: (f32, f32),
    inverse_short: f32,
}

/// 柔光取亮部：亮度过阈值后平滑过渡。写法同 filter.wgsl。
#[inline]
fn bright(c: [f32; 3]) -> [f32; 3] {
    let weight = ease(((luma(c) - 0.4) / 0.6).clamp(0.0, 1.0));
    c.map(|v| v.max(0.0) * weight)
}

/// 柔光网格：整幅第 first 格起的 size 个格子，每格是格子里各像素亮部的平均，三个通道连续存放。
struct Grid {
    data: Vec<f32>,
    first: (usize, usize),
    size: (usize, usize),
    cell: f32,
}

impl Grid {
    /// colored 是从整幅 origin 起、宽 width 的一块调色结果。格子按整幅坐标对齐，块边上的格子只平均块里的像素。
    fn reduce(colored: &[f32], alpha: Option<&[f32]>, width: usize, origin: (usize, usize), cell: usize) -> Grid {
        let height = colored.len() / (width * 3);
        let first = (origin.0 / cell, origin.1 / cell);
        let size = ((origin.0 + width).div_ceil(cell) - first.0, (origin.1 + height).div_ceil(cell) - first.1);
        let mut data = vec![0f32; size.0 * size.1 * 3];
        data.par_chunks_mut(size.0 * 3).enumerate().for_each(|(row, out)| {
            let gy = first.1 + row;
            let (top, bottom) = ((gy * cell).max(origin.1) - origin.1, ((gy + 1) * cell).min(origin.1 + height) - origin.1);
            for (column, value) in out.chunks_exact_mut(3).enumerate() {
                let gx = first.0 + column;
                let (left, right) = ((gx * cell).max(origin.0) - origin.0, ((gx + 1) * cell).min(origin.0 + width) - origin.0);
                let mut sum = [0f32; 3];
                for y in top..bottom {
                    for x in left..right {
                        let pixel = y * width + x;
                        let index = pixel * 3;
                        let b = bright([colored[index], colored[index + 1], colored[index + 2]]);
                        let coverage = alpha.map_or(1.0, |a| a[pixel]);
                        for k in 0..3 { sum[k] += b[k] * coverage; }
                    }
                }
                let count = ((bottom - top) * (right - left)) as f32;
                for k in 0..3 { value[k] = sum[k] / count; }
            }
        });
        Grid { data, first, size, cell: cell as f32 }
    }

    /// 三遍盒式模糊，每遍先横后竖。窗口在边上截断，按实际格数取平均。写法同 filter.wgsl。
    fn blur(&mut self, radius: usize) {
        let (width, height) = self.size;
        for _ in 0..3 {
            for horizontal in [true, false] {
                let source = self.data.clone();
                let length = if horizontal { width } else { height };
                self.data.par_chunks_mut(3).enumerate().for_each(|(index, value)| {
                    let (column, row) = (index % width, index / width);
                    let position = if horizontal { column } else { row };
                    let (low, high) = (position.saturating_sub(radius), (position + radius).min(length - 1));
                    let mut sum = [0f32; 3];
                    for n in low..=high {
                        let cell = if horizontal { row * width + n } else { n * width + column } * 3;
                        for k in 0..3 { sum[k] += source[cell + k]; }
                    }
                    let count = (high - low + 1) as f32;
                    for k in 0..3 { value[k] = sum[k] / count; }
                });
            }
        }
    }

    /// 整幅坐标 (x, y)（像素中心）处双线性取值；超出网格时取边上的格子。
    #[inline]
    fn sample(&self, x: f32, y: f32) -> [f32; 3] {
        let u = (x / self.cell - 0.5).clamp(self.first.0 as f32, (self.first.0 + self.size.0 - 1) as f32);
        let v = (y / self.cell - 0.5).clamp(self.first.1 as f32, (self.first.1 + self.size.1 - 1) as f32);
        let (bu, bv) = (u.floor(), v.floor());
        let (fu, fv) = (u - bu, v - bv);
        let (i0, j0) = (bu as usize - self.first.0, bv as usize - self.first.1);
        let (i1, j1) = ((i0 + 1).min(self.size.0 - 1), (j0 + 1).min(self.size.1 - 1));
        let at = |i: usize, j: usize, k: usize| self.data[(j * self.size.0 + i) * 3 + k];
        std::array::from_fn(|k| {
            let top = at(i0, j0, k) * (1.0 - fu) + at(i1, j0, k) * fu;
            let bottom = at(i0, j1, k) * (1.0 - fu) + at(i1, j1, k) * fu;
            top * (1.0 - fv) + bottom * fv
        })
    }
}

#[pyfunction]
#[pyo3(signature = (pixels, output, params, lut, origin, full, *, alpha=None, threads=1, cancelled))]
pub fn filter_render(py: Python<'_>, pixels: PyReadonlyArray3<'_, f32>, mut output: PyReadwriteArray3<'_, f32>,
    params: Vec<f32>, lut: Option<PyReadonlyArray4<'_, f32>>, origin: (usize, usize), full: (usize, usize),
    alpha: Option<PyReadonlyArray2<'_, f32>>, threads: usize, cancelled: Py<PyAny>) -> PyResult<()> {
    let shape = pixels.shape().to_vec();
    let (height, width) = (shape[0], shape[1]);
    if shape[2] != 3 || output.shape() != shape.as_slice() || params.len() != PACK_SIZE
        || alpha.as_ref().is_some_and(|a| a.shape() != &shape[..2])
        || params.iter().any(|v| !v.is_finite()) || origin.0 + width > full.0 || origin.1 + height > full.1 {
        return Err(pyo3::exceptions::PyValueError::new_err("invalid filter specification"));
    }
    let lut_shape = lut.as_ref().map(|table| table.shape().to_vec());
    if let Some(shape) = &lut_shape {
        if shape.len() != 4 || shape[0] < 2 || shape[0] > 65 || shape[1] != shape[0] || shape[2] != shape[0] || shape[3] != 3 {
            return Err(pyo3::exceptions::PyValueError::new_err("invalid LUT"));
        }
    }
    let source = pixels.as_slice()?;
    let alpha = alpha.as_ref().map(|a| a.as_slice()).transpose()?;
    let table = lut.as_ref().map(|table| table.as_slice()).transpose()?;
    let target = output.as_slice_mut()?;
    let cancelled = Cancellation::new(cancelled);
    py.allow_threads(|| thread_pools::install(Some(threads), || -> PyResult<()> {
        cancelled.poll_here();
        let lut = table.map(|table| Lut { table, size: lut_shape.as_ref().unwrap()[0] });
        let grading = params[1..10].iter().any(|v| *v != 0.0);
        let frame = Frame { center: (full.0 as f32 * 0.5, full.1 as f32 * 0.5),
                            inverse_short: 1.0 / full.0.min(full.1).max(1) as f32 };
        let glow = params[12] > 0.0;
        let row = width * 3;
        let at = |band: usize, index: usize| ((origin.0 + index % width) as f32 + 0.5,
                                               (origin.1 + band * BAND_ROWS + index / width) as f32 + 0.5);
        // 开柔光时第一遍只算调色部分，留给网格取亮部；不开时一遍做完
        target.par_chunks_mut(row * BAND_ROWS).zip(source.par_chunks(row * BAND_ROWS)).enumerate()
            .try_for_each(|(band, (out, input))| -> PyResult<()> {
                check(&cancelled)?;
                for (index, (o, i)) in out.chunks_exact_mut(3).zip(input.chunks_exact(3)).enumerate() {
                    let c = color(&params, lut.as_ref(), grading, [i[0], i[1], i[2]]);
                    if glow {
                        o.copy_from_slice(&c);
                    } else {
                        let (x, y) = at(band, index);
                        o.copy_from_slice(&finish(&params, &frame, x, y, c));
                    }
                }
                Ok(())
            })?;
        if !glow || height == 0 {
            return Ok(());
        }
        let mut grid = Grid::reduce(target, alpha, width, origin, params[21] as usize);
        check(&cancelled)?;
        grid.blur(params[22] as usize);
        target.par_chunks_mut(row * BAND_ROWS).enumerate().try_for_each(|(band, out)| -> PyResult<()> {
            check(&cancelled)?;
            for (index, o) in out.chunks_exact_mut(3).enumerate() {
                let (x, y) = at(band, index);
                let g = grid.sample(x, y);
                let c = std::array::from_fn(|k| o[k] + params[12] * params[13 + k] * g[k]);
                o.copy_from_slice(&finish(&params, &frame, x, y, c));
            }
            Ok(())
        })
    }))?
}
