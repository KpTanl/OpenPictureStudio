//! .cube 文本的扫描：数值行读进一个数组，指令行原样交回。格式规则由 src/core/filters/lut.py 判断。
use numpy::PyArray1;
use pyo3::prelude::*;

/// 以字母开头的行是指令，其余每行要正好三个数；有一行不合格时数值为 None。
fn scan(text: &str) -> (Vec<&str>, Option<Vec<f64>>) {
    let mut directives = Vec::new();
    let mut values = Vec::with_capacity(text.len() / 9);
    let mut valid = true;
    for line in text.split(['\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\u{85}', '\u{2028}', '\u{2029}']) {
        let line = line.split_once('#').map_or(line, |(before, _)| before).trim();
        let Some(first) = line.chars().next() else { continue };
        if first.is_alphabetic() {
            directives.push(line);
        } else if valid {
            let start = values.len();
            valid = line.split_whitespace().take(4).all(|token| token.parse().map(|value| values.push(value)).is_ok())
                && values.len() == start + 3;
        }
    }
    (directives, valid.then_some(values))
}

type Cube<'py> = (Vec<String>, Option<Bound<'py, PyArray1<f64>>>);

#[pyfunction]
pub fn lut_scan<'py>(py: Python<'py>, text: &str) -> Cube<'py> {
    let (directives, values) = py.allow_threads(|| scan(text));
    (directives.into_iter().map(str::to_owned).collect(), values.map(|values| PyArray1::from_vec_bound(py, values)))
}
