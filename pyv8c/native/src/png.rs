//! zlib level 1 with a sync flush, matching Chromium's low-compression PNG stream.
use std::io::Write;

use flate2::write::ZlibEncoder;
use flate2::Compression;
use pyo3::exceptions::PyOSError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

/// Compress one filtered PNG payload the way `SkPngRustEncoder` level `kLow` does.
///
/// The first buffer ends at `Z_SYNC_FLUSH`. The second is the `Z_FINISH` tail.
#[pyfunction]
pub fn zlib_level1<'py>(
    py: Python<'py>,
    data: &[u8],
) -> PyResult<(Bound<'py, PyBytes>, Bound<'py, PyBytes>)> {
    let mut encoder = ZlibEncoder::new(Vec::new(), Compression::new(1));
    encoder
        .write_all(data)
        .map_err(|error| PyOSError::new_err(error.to_string()))?;
    encoder
        .flush()
        .map_err(|error| PyOSError::new_err(error.to_string()))?;
    let synced = encoder.get_ref().clone();
    let finished = encoder
        .finish()
        .map_err(|error| PyOSError::new_err(error.to_string()))?;
    Ok((
        PyBytes::new(py, &synced),
        PyBytes::new(py, &finished[synced.len()..]),
    ))
}
