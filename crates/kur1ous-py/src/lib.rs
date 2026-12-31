//! PyO3 bindings exposing the Rust core to Python.
//!
//! Compiled by maturin as `kur1ous._native` (see `pyproject.toml`). The
//! pure-Python package in `python/kur1ous/` imports it and provides the
//! ergonomic API surface on top.
//!
//! Encode/decode functions exchange the member payload as a JSON string: the
//! Python dataclasses serialize to the same schema the Rust structs use.

use pyo3::buffer::PyBuffer;
use pyo3::exceptions::{PyIOError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::PyBytes;

use kur1ous_animation::Clip;
use kur1ous_blend::BlendSet;
use kur1ous_camera::CameraRig;
use kur1ous_cache::Cache;
use kur1ous_combo::Combo;
use kur1ous_library::Library;
use kur1ous_material::Material;
use kur1ous_rig::Rig;
use kur1ous_geometry::Geometry;
use kur1ous_layout::Layout;
use kur1ous_light::LightRig;
use kur1ous_look::Look;
use kur1ous_model::Model;
use kur1ous_pointcloud::PointCloud;
use kur1ous_volume::VolumeSet;
use kur1ous_reference::ReferenceSet;

/// Hash arbitrary bytes and return the lowercase hex SHA-256.
#[pyfunction]
fn sha256_hex(data: &[u8]) -> String {
    kur1ous_hash::sha256_hex(data)
}

/// Open a `.krs*` container and list its index records.
///
/// Returns a list of `(kind, offset, size, hex_hash)` tuples.
#[pyfunction]
fn read_records(path: &str) -> PyResult<Vec<(u8, u64, u64, String)>> {
    let mapped = kur1ous_index::MappedFile::open(path).map_err(PyIOError::new_err)?;
    let index = mapped.index();
    let header = index
        .header_copy()
        .ok_or_else(|| value_err("not a valid kur1ous container"))?;

    let mut out = Vec::with_capacity(header.record_count as usize);
    for i in 0..header.record_count as usize {
        let record = index
            .record(i)
            .ok_or_else(|| value_err(format!("not a valid kur1ous container: invalid record {i}")))?;
        out.push((
            record.kind,
            record.offset,
            record.size,
            kur1ous_hash::hex(&record.hash),
        ));
    }
    Ok(out)
}

/// Declare the `encode_*`/`decode_*` pair for one JSON member.
///
/// Every member crosses the boundary the same way — a JSON string in, a
/// container out, and back — so the only things that vary are the Rust type, the
/// Python-visible names and the extension in the doc comment. The geometry
/// functions below exchange buffers instead and are deliberately not built here.
/// Declare and register a member's functions, in one place.
///
/// These used to be two lists: `member_functions!` declared `#[pyfunction]`s and a hand-written
/// `add_function` list registered them. A member missing from the second compiled perfectly and
/// was invisible at runtime, which is exactly what happened to `encode_rig` - it passed its tests
/// and `hasattr` said no. One invocation now does both.
macro_rules! member_module {
    ($m:expr; $( $type:ty, $encode:ident, $decode:ident, $ext:literal );+ $(;)?) => {
        $(
            member_functions!($type, $encode, $decode, $ext);
        )+
        $(
            $m.add_function(wrap_pyfunction!($encode, $m)?)?;
            $m.add_function(wrap_pyfunction!($decode, $m)?)?;
        )+
    };
}

macro_rules! member_functions {
    ($type:ty, $encode:ident, $decode:ident, $ext:literal) => {
        #[doc = concat!("Encode a ", stringify!($type), " from its JSON form into a `", $ext, "` container.")]
        #[pyfunction]
        fn $encode(py: Python<'_>, payload_json: &str) -> PyResult<Py<PyBytes>> {
            let value: $type = serde_json::from_str(payload_json).map_err(value_err)?;
            let bytes = value.encode().map_err(value_err)?;
            Ok(PyBytes::new_bound(py, &bytes).unbind())
        }

        #[doc = concat!("Decode a `", $ext, "` container into its JSON member form.")]
        #[pyfunction]
        fn $decode(data: &[u8]) -> PyResult<String> {
            let value = <$type>::decode(data).map_err(value_err)?;
            serde_json::to_string(&value).map_err(value_err)
        }
    };
}

// Every member, declared and registered by the one invocation inside `_native` below.

/// The content address of a container's first record, as hex.
///
/// This is what a `.krsz` binding stores — the SHA-256 of the member's canonical payload —
/// and nothing in Python could compute it before, which is exactly why a look's
/// `material_hash` had to be invented by hand. Generic on purpose: any member can report its
/// own address this way without a per-type binding.
#[pyfunction]
fn container_hash(data: &[u8]) -> PyResult<String> {
    let index = kur1ous_index::Index::from_bytes(data);
    let record = index
        .record(0)
        .ok_or_else(|| value_err("not a kur1ous container: no index record"))?;
    Ok(record.hash.iter().map(|byte| format!("{byte:02x}")).collect())
}

/// Read a flat `f32` buffer, treating a zero-length input as an empty buffer.
///
/// PyO3's `PyBuffer` extraction rejects zero-length buffers ("buffer contents are
/// insufficiently aligned for f32"), which turned a degenerate mesh into an
/// opaque buffer error. An empty buffer is simply empty.
fn read_f32_buffer(obj: &Bound<'_, PyAny>, what: &str) -> PyResult<Vec<f32>> {
    let length = obj.len().map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err(format!(
            "{what} must be an f32 buffer or sequence (for example array('f'))"
        ))
    })?;
    if length == 0 {
        return Ok(Vec::new());
    }
    let buffer = PyBuffer::<f32>::get_bound(obj).map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err(format!(
            "{what} must be an f32 buffer (for example array('f'))"
        ))
    })?;
    let mut out = vec![0.0f32; buffer.item_count()];
    buffer.copy_to_slice(obj.py(), &mut out)?;
    Ok(out)
}

/// Read a flat `i32` buffer; see [`read_f32_buffer`] for the empty case.
fn read_i32_buffer(obj: &Bound<'_, PyAny>, what: &str) -> PyResult<Vec<i32>> {
    let length = obj.len().map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err(format!(
            "{what} must be an i32 buffer or sequence (for example array('i'))"
        ))
    })?;
    if length == 0 {
        return Ok(Vec::new());
    }
    let buffer = PyBuffer::<i32>::get_bound(obj).map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err(format!(
            "{what} must be an i32 buffer (for example array('i'))"
        ))
    })?;
    let mut out = vec![0i32; buffer.item_count()];
    buffer.copy_to_slice(obj.py(), &mut out)?;
    Ok(out)
}

/// Encode geometry buffers into a `.krsgeo` blob plus its SHA-256.
///
/// `verts` is a flat `f32` buffer of `N*3` positions (copied out of the buffer
/// protocol); `matrix` is a row-major 4x4 mapping object-local space to
/// canonical Y-up meters; `poly_offsets` has one prefix offset per polygon plus
/// a final end offset; `indices` is the flattened vertex-index buffer.
/// `corner_uvs`, when present, is a flat f32 buffer of U/V pairs in index order.
/// `face_slots`, when present, is a flat i32 buffer with one material-slot index
/// per polygon (parallel to `polys`); an all-zero buffer is the same as omitting
/// it, so both produce the same content address.
/// `encoding` is `"ascii"` or `"binary"`. Returns `(blob, hash32)`.
#[pyfunction(signature = (verts, matrix, poly_offsets, indices, encoding, corner_uvs=None, face_slots=None, attributes=None, corner_normals=None, uv_sets=None))]
fn encode_geometry(
    py: Python<'_>,
    verts: &Bound<'_, PyAny>,
    matrix: [f32; 16],
    poly_offsets: &Bound<'_, PyAny>,
    indices: &Bound<'_, PyAny>,
    encoding: &str,
    corner_uvs: Option<&Bound<'_, PyAny>>,
    face_slots: Option<&Bound<'_, PyAny>>,
    attributes: Option<Vec<(String, Vec<f32>)>>,
    corner_normals: Option<&Bound<'_, PyAny>>,
    uv_sets: Option<Vec<(String, Vec<f32>)>>,
) -> PyResult<(Py<PyBytes>, Py<PyBytes>)> {
    let verts_vec = read_f32_buffer(verts, "verts")?;
    let offsets_vec = read_i32_buffer(poly_offsets, "poly_offsets")?;
    let indices_vec = read_i32_buffer(indices, "indices")?;

    let mut geometry = build_geometry(&verts_vec, &matrix, &offsets_vec, &indices_vec)?;
    if let Some(corner_uvs) = corner_uvs {
        let uv_vec = read_f32_buffer(corner_uvs, "corner_uvs")?;
        if uv_vec.len() != indices_vec.len() * 2 {
            return Err(PyValueError::new_err(
                "corner UV buffer must contain one U/V pair per polygon index",
            ));
        }
        geometry.corner_uvs = Some(uv_vec.chunks_exact(2).map(|uv| [uv[0], uv[1]]).collect());
    }
    if let Some(face_slots) = face_slots {
        let slots = read_i32_buffer(face_slots, "face_slots")?;
        let poly_count = offsets_vec.len().saturating_sub(1);
        if slots.len() != poly_count {
            return Err(PyValueError::new_err(
                "face slot buffer must contain one material slot index per polygon",
            ));
        }
        let mut converted = Vec::with_capacity(slots.len());
        for (polygon, &slot) in slots.iter().enumerate() {
            if !(0..=u16::MAX as i32).contains(&slot) {
                return Err(PyValueError::new_err(format!(
                    "face {polygon} has out-of-range material slot {slot}"
                )));
            }
            converted.push(slot as u16);
        }
        geometry.face_slots = Some(converted);
    }
    if let Some(attributes) = attributes {
          // The width is inferred from the data and the vertex count: the caller supplies the
          // values it has, and a buffer that does not divide evenly is refused rather than guessed.
          let vertex_count = verts_vec.len() / 3;
          let mut converted = Vec::with_capacity(attributes.len());
          for (name, data) in attributes {
              if vertex_count == 0 || data.is_empty() || data.len() % vertex_count != 0 {
                  return Err(PyValueError::new_err(format!(
                      "attribute {name:?} must carry the same number of floats per vertex"
                  )));
              }
              converted.push(kur1ous_geometry::Attribute {
                  name,
                  width: (data.len() / vertex_count) as u32,
                  data,
              });
          }
          geometry.attributes = Some(converted);
      }
    if let Some(corner_normals) = corner_normals {
        let normals_vec = read_f32_buffer(corner_normals, "corner_normals")?;
        if normals_vec.len() != indices_vec.len() * 3 {
            return Err(PyValueError::new_err(
                "corner normal buffer must contain one XYZ vector per polygon index",
            ));
        }
        let nm = normal_matrix(&matrix);
        geometry.corner_normals = Some(
            normals_vec
                .chunks_exact(3)
                .map(|n| {
                    let tx = nm[0] * n[0] + nm[1] * n[1] + nm[2] * n[2];
                    let ty = nm[3] * n[0] + nm[4] * n[1] + nm[5] * n[2];
                    let tz = nm[6] * n[0] + nm[7] * n[1] + nm[8] * n[2];
                    let len_sq = tx * tx + ty * ty + tz * tz;
                    if len_sq.is_finite() && len_sq > 0.0 {
                        let inv_len = len_sq.sqrt().recip();
                        [tx * inv_len, ty * inv_len, tz * inv_len]
                    } else {
                        [tx, ty, tz]
                    }
                })
                .collect(),
        );
    }
    if let Some(uv_sets) = uv_sets {
        let mut converted = Vec::with_capacity(uv_sets.len());
        for (name, data) in uv_sets {
            if data.len() != indices_vec.len() * 2 {
                return Err(PyValueError::new_err(format!(
                    "UV set {name:?} must contain one U/V pair per polygon index"
                )));
            }
            converted.push(kur1ous_geometry::UvSet {
                name,
                uvs: data.chunks_exact(2).map(|uv| [uv[0], uv[1]]).collect(),
            });
        }
        geometry.uv_sets = Some(converted);
    }
      // "Every face uses slot 0" says nothing, so drop it: a caller passing a zeros
    // buffer then gets the same address as one passing nothing at all.
    let geometry = geometry.normalized();
    let encoded = geometry.encode(encoding).map_err(value_err)?;
    // The content address covers the *canonical* (binary) form rather than the
    // payload we happen to write, so one geometry has one address no matter which
    // encoding the caller chose. Hashing the written payload instead would make
    // ascii and binary copies of the same mesh distinct addresses, breaking
    // dedupe and invalidating any cache keyed on geometry_hash whenever the
    // encoding setting changed. For a binary payload this is the blob's own hash.
    let canonical = if encoding == "binary" {
        encoded.clone()
    } else {
        geometry.encode_binary().map_err(value_err)?
    };
    let hash = kur1ous_hash::sha256(&canonical);
    Ok((
        PyBytes::new_bound(py, &encoded).unbind(),
        PyBytes::new_bound(py, &hash).unbind(),
    ))
}

fn geometry_to_flat(
    geometry: &Geometry,
    scene_up: &str,
    scale: f32,
) -> (Vec<f32>, Vec<u32>, Vec<u32>) {
    let inv = if scale != 0.0 { 1.0 / scale } else { 1.0 };

    let mut out_verts = Vec::with_capacity(geometry.verts.len() * 3);
    for v in &geometry.verts {
        let (x, y, z) = canonical_to_scene(v[0], v[1], v[2], scene_up);
        out_verts.push(x * inv);
        out_verts.push(y * inv);
        out_verts.push(z * inv);
    }

    let mut offsets = Vec::with_capacity(geometry.polys.len() + 1);
    offsets.push(0u32);
    let mut indices = Vec::new();
    for poly in &geometry.polys {
        indices.extend_from_slice(poly);
        offsets.push(indices.len() as u32);
    }
    (out_verts, offsets, indices)
}

fn slice_as_memoryview<T: bytemuck::Pod>(
    py: Python<'_>,
    data: &[T],
    format: &str,
) -> PyResult<Py<PyAny>> {
    let raw = bytemuck::cast_slice(data);
    let bytes = PyBytes::new_bound(py, raw);
    let builtins = py.import_bound("builtins")?;
    let mv = builtins.call_method1("memoryview", (bytes,))?;
    let typed = mv.call_method1("cast", (format,))?;
    Ok(typed.unbind())
}

/// Decode a `.krsgeo` blob into flat buffers, converted to scene space.
///
/// Returns `(verts_flat, poly_offsets, indices)`; `verts_flat` is `N*3`
/// floats in the target scene's up axis and units.
#[pyfunction]
fn decode_geometry(
    data: &[u8],
    scene_up: &str,
    scale: f32,
) -> PyResult<(Vec<f32>, Vec<u32>, Vec<u32>)> {
    let geometry = Geometry::decode(data).map_err(value_err)?;
    Ok(geometry_to_flat(&geometry, scene_up, scale))
}

/// Decode geometry and return optional flat per-corner U/V coordinates.
#[pyfunction]
fn decode_geometry_uv(
    data: &[u8],
    scene_up: &str,
    scale: f32,
) -> PyResult<(Vec<f32>, Vec<u32>, Vec<u32>, Option<Vec<f32>>)> {
    let geometry = Geometry::decode(data).map_err(value_err)?;
    let (verts, offsets, indices) = geometry_to_flat(&geometry, scene_up, scale);
    let corner_uvs = geometry
        .corner_uvs
        .map(|uvs| uvs.into_iter().flatten().collect());
    Ok((verts, offsets, indices, corner_uvs))
}

/// Decode geometry including the optional per-face material slot indices.
///
/// Returns `(verts_flat, poly_offsets, indices, corner_uvs, face_slots)`. The
/// extra value over [`decode_geometry_uv`] is why this is a separate function:
/// existing callers keep their arity. `face_slots` is one index per polygon, or
/// `None` when the assignment was never recorded (all faces use slot 0).
#[pyfunction]
fn decode_geometry_full(
    data: &[u8],
    scene_up: &str,
    scale: f32,
) -> PyResult<(
    Vec<f32>,
    Vec<u32>,
    Vec<u32>,
    Option<Vec<f32>>,
    Option<Vec<u16>>,
)> {
    let geometry = Geometry::decode(data).map_err(value_err)?;
    let (verts, offsets, indices) = geometry_to_flat(&geometry, scene_up, scale);
    let corner_uvs = geometry
        .corner_uvs
        .map(|uvs| uvs.into_iter().flatten().collect());
    Ok((verts, offsets, indices, corner_uvs, geometry.face_slots))
}

/// Decode geometry into typed read-only `memoryview` buffers without per-element Python boxing.
///
/// Returns `(verts_f32, offsets_u32, indices_u32, corner_uvs_f32_or_none, face_slots_u16_or_none)`.
#[pyfunction]
fn decode_geometry_buffers(
    py: Python<'_>,
    data: &[u8],
    scene_up: &str,
    scale: f32,
) -> PyResult<(
    Py<PyAny>,
    Py<PyAny>,
    Py<PyAny>,
    Option<Py<PyAny>>,
    Option<Py<PyAny>>,
)> {
    let geometry = Geometry::decode(data).map_err(value_err)?;
    let (verts, offsets, indices) = geometry_to_flat(&geometry, scene_up, scale);
    let verts_mv = slice_as_memoryview(py, &verts, "f")?;
    let offsets_mv = slice_as_memoryview(py, &offsets, "I")?;
    let indices_mv = slice_as_memoryview(py, &indices, "I")?;
    let corner_uvs_mv = match &geometry.corner_uvs {
        Some(uvs) => Some(slice_as_memoryview(py, uvs, "f")?),
        None => None,
    };
    let face_slots_mv = match &geometry.face_slots {
        Some(slots) => Some(slice_as_memoryview(py, slots, "H")?),
        None => None,
    };
    Ok((verts_mv, offsets_mv, indices_mv, corner_uvs_mv, face_slots_mv))
}

fn build_geometry(
    verts: &[f32],
    matrix: &[f32; 16],
    poly_offsets: &[i32],
    indices: &[i32],
) -> Result<Geometry, PyErr> {
    if verts.len() % 3 != 0 {
        return Err(PyValueError::new_err(
            "vertex buffer length must be a multiple of 3",
        ));
    }
    let vert_count = verts.len() / 3;
    let mut out_verts = Vec::with_capacity(vert_count);
    for i in 0..vert_count {
        let (x, y, z) = (verts[i * 3], verts[i * 3 + 1], verts[i * 3 + 2]);
        let xw = matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3];
        let yw = matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7];
        let zw = matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11];
        out_verts.push([xw, yw, zw]);
    }

    let poly_count = poly_offsets.len().saturating_sub(1);
    let mut polys = Vec::with_capacity(poly_count);
    for i in 0..poly_count {
        let start = poly_offsets[i] as usize;
        let end = poly_offsets[i + 1] as usize;
        if start > end || end > indices.len() {
            return Err(PyValueError::new_err("invalid polygon offsets"));
        }
        let mut poly = Vec::with_capacity(end - start);
        for &idx in &indices[start..end] {
            if idx < 0 {
                return Err(PyValueError::new_err("negative vertex index"));
            }
            poly.push(idx as u32);
        }
        polys.push(poly);
    }
    Ok(Geometry::new(out_verts, polys))
}

fn normal_matrix(matrix: &[f32; 16]) -> [f32; 9] {
    let (a, b, c) = (matrix[0], matrix[1], matrix[2]);
    let (d, e, f) = (matrix[4], matrix[5], matrix[6]);
    let (g, h, i) = (matrix[8], matrix[9], matrix[10]);

    let c00 = e * i - f * h;
    let c01 = -(d * i - f * g);
    let c02 = d * h - e * g;
    let c10 = -(b * i - c * h);
    let c11 = a * i - c * g;
    let c12 = -(a * h - b * g);
    let c20 = b * f - c * e;
    let c21 = -(a * f - c * d);
    let c22 = a * e - b * d;

    let det = a * c00 + b * c01 + c * c02;
    if !det.is_finite() || det.abs() <= 1e-12 {
        return [a, b, c, d, e, f, g, h, i];
    }
    let inv_det = 1.0 / det;
    [
        c00 * inv_det,
        c01 * inv_det,
        c02 * inv_det,
        c10 * inv_det,
        c11 * inv_det,
        c12 * inv_det,
        c20 * inv_det,
        c21 * inv_det,
        c22 * inv_det,
    ]
}

fn canonical_to_scene(x: f32, y: f32, z: f32, scene_up: &str) -> (f32, f32, f32) {
    if scene_up == "Y" {
        (x, y, z)
    } else {
        (x, -z, y)
    }
}

fn value_err(err: impl std::fmt::Display) -> PyErr {
    PyValueError::new_err(err.to_string())
}

/// A member's canonical payload bytes, from its JSON form.
///
/// A bundle holds **payloads**, not the members' containers: these are the same bytes a container's
/// record hashes, which is what lets the manifest's addresses be verified against what is inside.
fn member_payload<T: serde::de::DeserializeOwned + serde::Serialize>(json: &str) -> PyResult<Vec<u8>> {
    let value: T = serde_json::from_str(json).map_err(value_err)?;
    serde_json::to_vec(&value).map_err(value_err)
}

/// Build a `.krsc` bundle from the members themselves.
///
/// The manifest is built here rather than passed in, so a caller cannot name an address that is not
/// what the payload hashes to: both are derived from the same bytes, and the bundle verifies them.
/// Geometry is raw `.krsgeo` payload bytes; materials are their members' JSON forms, in the look's
/// binding order.
#[pyfunction]
#[pyo3(signature = (name, model_json, look_json=None, light_json=None, geometry=None, materials=None, textures=None, layout_json=None, camera_json=None))]
fn bundle_combo(
    py: Python<'_>,
    name: &str,
    model_json: &str,
    look_json: Option<&str>,
    light_json: Option<&str>,
    geometry: Option<&[u8]>,
    materials: Option<Vec<String>>,
    textures: Option<Vec<Vec<u8>>>,
    layout_json: Option<&str>,
    camera_json: Option<&str>,
) -> PyResult<Py<PyBytes>> {
    let model = member_payload::<Model>(model_json)?;
    let look = match look_json {
        Some(text) => Some(member_payload::<Look>(text)?),
        None => None,
    };
    let light = match light_json {
        Some(text) => {
            let rig: LightRig = serde_json::from_str(text).map_err(value_err)?;
            for item in &rig.lights {
                item.validate().map_err(value_err)?;
            }
            Some(serde_json::to_vec(&rig).map_err(value_err)?)
        }
        None => None,
    };
    let geometry = geometry.map(|bytes| bytes.to_vec());
    let mut material_payloads: Vec<Vec<u8>> = Vec::new();
    for text in materials.unwrap_or_default() {
        material_payloads.push(member_payload::<Material>(&text)?);
    }
    let texture_payloads: Vec<Vec<u8>> = textures.unwrap_or_default();
    for bytes in &texture_payloads {
        kur1ous_texture::validate(bytes).map_err(value_err)?;
    }
    let layout = match layout_json {
        Some(text) => Some(member_payload::<Layout>(text)?),
        None => None,
    };
    let camera = match camera_json {
        Some(text) => Some(member_payload::<CameraRig>(text)?),
        None => None,
    };

    let mut combo = Combo::new(name, kur1ous_hash::sha256(&model));
    if let Some(bytes) = &geometry {
        combo = combo.with_geometry(kur1ous_hash::sha256(bytes));
    }
    if let Some(bytes) = &look {
        combo = combo.with_look(kur1ous_hash::sha256(bytes));
    }
    if let Some(bytes) = &light {
        combo = combo.with_light(kur1ous_hash::sha256(bytes));
    }
    if !material_payloads.is_empty() {
        combo = combo.with_materials(
            material_payloads
                .iter()
                .map(|bytes| kur1ous_hash::sha256(bytes))
                .collect(),
        );
    }
    if !texture_payloads.is_empty() {
        combo = combo.with_textures(
            texture_payloads
                .iter()
                .map(|bytes| kur1ous_hash::sha256(bytes))
                .collect(),
        );
    }
    if let Some(bytes) = &layout {
        combo = combo.with_layout(kur1ous_hash::sha256(bytes));
    }
    if let Some(bytes) = &camera {
        combo = combo.with_camera(kur1ous_hash::sha256(bytes));
    }

    let material_refs: Vec<&[u8]> = material_payloads
        .iter()
        .map(|bytes| bytes.as_slice())
        .collect();
      let texture_refs: Vec<&[u8]> = texture_payloads
          .iter()
          .map(|bytes| bytes.as_slice())
          .collect();
    let parts = kur1ous_combo::BundleParts {
        model: &model,
        geometry: geometry.as_deref(),
        look: look.as_deref(),
        light: light.as_deref(),
        materials: &material_refs,
        textures: &texture_refs,
        layout: layout.as_deref(),
        camera: camera.as_deref(),
    };
    let bytes = combo.bundle(&parts).map_err(value_err)?;
    Ok(PyBytes::new_bound(py, &bytes).unbind())
}

/// Read a `.krsc` bundle back: the manifest, the members' JSON forms, the geometry bytes and the
/// materials' JSON forms in the look's binding order.
#[pyfunction]
fn unpack_combo(
    py: Python<'_>,
    data: &[u8],
) -> PyResult<(
    String,
    String,
    Option<String>,
    Option<String>,
    Option<Py<PyBytes>>,
    Vec<String>,
      Vec<Py<PyBytes>>,
    Option<String>,
    Option<String>,
)> {
    let unpacked = kur1ous_combo::unpack(data).map_err(value_err)?;
    let manifest = serde_json::to_string(&unpacked.combo).map_err(value_err)?;
    let model: Model = serde_json::from_slice(unpacked.model.as_ref()).map_err(value_err)?;
    let model_json = serde_json::to_string(&model).map_err(value_err)?;
    let look = match unpacked.look {
        Some(bytes) => {
            let value: Look = serde_json::from_slice(bytes.as_ref()).map_err(value_err)?;
            Some(serde_json::to_string(&value).map_err(value_err)?)
        }
        None => None,
    };
    let light = match unpacked.light {
        Some(bytes) => {
            let value: LightRig = serde_json::from_slice(bytes.as_ref()).map_err(value_err)?;
            Some(serde_json::to_string(&value).map_err(value_err)?)
        }
        None => None,
    };
    let geometry = unpacked
        .geometry
        .map(|bytes| PyBytes::new_bound(py, bytes.as_ref()).unbind());
    let mut materials = Vec::with_capacity(unpacked.materials.len());
    for bytes in unpacked.materials {
        let value: Material = serde_json::from_slice(bytes.as_ref()).map_err(value_err)?;
        materials.push(serde_json::to_string(&value).map_err(value_err)?);
    }
    let mut textures = Vec::with_capacity(unpacked.textures.len());
      for bytes in unpacked.textures {
          textures.push(PyBytes::new_bound(py, bytes.as_ref()).unbind());
      }
      let layout = match unpacked.layout {
          Some(bytes) => {
              let value: Layout = serde_json::from_slice(bytes.as_ref()).map_err(value_err)?;
              Some(serde_json::to_string(&value).map_err(value_err)?)
          }
          None => None,
      };
      let camera = match unpacked.camera {
          Some(bytes) => {
              let value: CameraRig =
                  serde_json::from_slice(bytes.as_ref()).map_err(value_err)?;
              Some(serde_json::to_string(&value).map_err(value_err)?)
          }
          None => None,
      };
      Ok((
          manifest, model_json, look, light, geometry, materials, textures, layout, camera,
      ))
}

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(sha256_hex, m)?)?;
    m.add_function(wrap_pyfunction!(read_records, m)?)?;
    // Every member in one place: a name that is not in this list does not exist, and a member
    // in it is declared and registered together. The pair of lists that used to drift is gone.
    member_module!(m;
        Model, encode_model, decode_model, ".krsm";
        Look, encode_look, decode_look, ".krsz";
        LightRig, encode_light, decode_light, ".krsx";
        CameraRig, encode_camera, decode_camera, ".krscam";
        Layout, encode_layout, decode_layout, ".krsly";
        Material, encode_material, decode_material, ".krsmt";
        Rig, encode_rig, decode_rig, ".krsr";
        Clip, encode_animation, decode_animation, ".krsa";
        BlendSet, encode_blend, decode_blend, ".krsb";
        Combo, encode_combo, decode_combo, ".krsc";
        Library, encode_library, decode_library, ".krsl";
        Cache, encode_cache, decode_cache, ".krsf";
          PointCloud, encode_pointcloud, decode_pointcloud, ".krspt";
          VolumeSet, encode_volume, decode_volume, ".krsvol";
          ReferenceSet, encode_reference, decode_reference, ".krsref";
    );
    m.add_function(wrap_pyfunction!(bundle_combo, m)?)?;
    m.add_function(wrap_pyfunction!(unpack_combo, m)?)?;
    m.add_function(wrap_pyfunction!(bundle_cache, m)?)?;
    m.add_function(wrap_pyfunction!(bundle_library, m)?)?;
    m.add_function(wrap_pyfunction!(unpack_library, m)?)?;
    m.add_function(wrap_pyfunction!(unpack_cache, m)?)?;
    m.add_function(wrap_pyfunction!(container_hash, m)?)?;
    m.add_function(wrap_pyfunction!(container_payload, m)?)?;
    m.add_function(wrap_pyfunction!(compress_container, m)?)?;
    m.add_function(wrap_pyfunction!(decompress_container, m)?)?;
    m.add_function(wrap_pyfunction!(encode_geometry, m)?)?;
    m.add_function(wrap_pyfunction!(decode_geometry, m)?)?;
    m.add_function(wrap_pyfunction!(encode_texture, m)?)?;
    m.add_function(wrap_pyfunction!(decode_texture, m)?)?;
    m.add_function(wrap_pyfunction!(decode_geometry_uv, m)?)?;
    m.add_function(wrap_pyfunction!(decode_geometry_full, m)?)?;
    m.add_function(wrap_pyfunction!(decode_geometry_buffers, m)?)?;
    m.add_function(wrap_pyfunction!(decode_geometry_attributes, m)?)?;
    m.add_function(wrap_pyfunction!(decode_geometry_normals, m)?)?;
    m.add_function(wrap_pyfunction!(decode_geometry_uv_sets, m)?)?;
    m.add("RECORD_SIZE", kur1ous_index::RECORD_SIZE)?;
    m.add("VERSION", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}


/// One container: the cache manifest, then each distinct payload once, in first-appearance order.
///
/// The addresses are passed in and verified against what the payloads hash to, so a manifest and its
/// bundle cannot disagree about what a frame names.
#[pyfunction]
fn bundle_cache(
    py: Python<'_>,
    manifest: &[u8],
    payloads: Vec<(Vec<u8>, Vec<u8>)>,
) -> PyResult<Py<PyBytes>> {
    let cache = Cache::decode(manifest).map_err(|error| PyValueError::new_err(error.to_string()))?;
    let mut owned: Vec<([u8; 32], Vec<u8>)> = Vec::new();
    for (address, bytes) in payloads {
        let address: [u8; 32] = address
            .try_into()
            .map_err(|_| PyValueError::new_err("an address is 32 bytes"))?;
        owned.push((address, bytes));
    }
    let borrowed: Vec<([u8; 32], &[u8])> = owned
        .iter()
        .map(|(address, bytes)| (*address, bytes.as_slice()))
        .collect();
    let out = cache
        .bundle(&borrowed)
        .map_err(|error| PyValueError::new_err(error.to_string()))?;
    Ok(PyBytes::new_bound(py, &out).unbind())
}

/// Read a cache bundle back as `(manifest, [(address, payload)])`.
#[pyfunction]
fn unpack_cache(
    py: Python<'_>,
    data: &[u8],
) -> PyResult<(Py<PyBytes>, Vec<(Py<PyBytes>, Py<PyBytes>)>)> {
    let (cache, payloads) =
        Cache::unpack(data).map_err(|error| PyValueError::new_err(error.to_string()))?;
    let manifest = cache
        .encode()
        .map_err(|error| PyValueError::new_err(error.to_string()))?;
    Ok((
        PyBytes::new_bound(py, &manifest).unbind(),
        payloads
            .into_iter()
            .map(|(address, bytes)| {
                (
                    PyBytes::new_bound(py, &address).unbind(),
                    PyBytes::new_bound(py, &bytes).unbind(),
                )
            })
            .collect(),
    ))
}


/// One container: the library manifest, then each distinct payload once, in preset order.
#[pyfunction]
fn bundle_library(
    py: Python<'_>,
    manifest: &[u8],
    payloads: Vec<(Vec<u8>, Vec<u8>)>,
) -> PyResult<Py<PyBytes>> {
    let library = Library::decode(manifest).map_err(|error| PyValueError::new_err(error.to_string()))?;
    let mut owned: Vec<([u8; 32], Vec<u8>)> = Vec::new();
    for (address, bytes) in payloads {
        let address: [u8; 32] = address
            .try_into()
            .map_err(|_| PyValueError::new_err("an address is 32 bytes"))?;
        owned.push((address, bytes));
    }
    let borrowed: Vec<([u8; 32], &[u8])> = owned
        .iter()
        .map(|(address, bytes)| (*address, bytes.as_slice()))
        .collect();
    let out = library
        .bundle(&borrowed)
        .map_err(|error| PyValueError::new_err(error.to_string()))?;
    Ok(PyBytes::new_bound(py, &out).unbind())
}

/// Read a library bundle back as `(manifest, [(address, payload)])`.
#[pyfunction]
fn unpack_library(
    py: Python<'_>,
    data: &[u8],
) -> PyResult<(Py<PyBytes>, Vec<(Py<PyBytes>, Py<PyBytes>)>)> {
    let (library, payloads) =
        Library::unpack(data).map_err(|error| PyValueError::new_err(error.to_string()))?;
    let manifest = library
        .encode()
        .map_err(|error| PyValueError::new_err(error.to_string()))?;
    Ok((
        PyBytes::new_bound(py, &manifest).unbind(),
        payloads
            .into_iter()
            .map(|(address, bytes)| {
                (
                    PyBytes::new_bound(py, &address).unbind(),
                    PyBytes::new_bound(py, &bytes).unbind(),
                )
            })
            .collect(),
    ))
}


/// The payload bytes inside a single-record member container.
///
/// A member's address is the SHA-256 of *this*, while `encode` returns the container around it, so a
/// caller that needs the payload (bundles hash payloads) must ask for it rather than slice offsets.
#[pyfunction]
fn container_payload(py: Python<'_>, data: &[u8]) -> PyResult<Py<PyBytes>> {
    let index = kur1ous_index::Index::from_bytes(data);
    let record = index
        .record(0)
        .ok_or_else(|| PyValueError::new_err("not a member container"))?;
    let payload = index
        .payload_uncompressed(&record)
        .ok_or_else(|| PyValueError::new_err("the record has no payload"))?;
    let found = kur1ous_hash::sha256(&payload);
    if found != record.hash {
        return Err(PyValueError::new_err(format!(
            "corrupted payload (hash mismatch: expected {}, found {})",
            kur1ous_hash::hex(&record.hash),
            kur1ous_hash::hex(&found),
        )));
    }
    Ok(PyBytes::new_bound(py, &payload).unbind())
}

/// Compress every record payload in `data` with zlib when smaller, preserving uncompressed content
/// addresses in `record.hash`.
#[pyfunction]
fn compress_container(py: Python<'_>, data: &[u8]) -> PyResult<Py<PyBytes>> {
    let out = kur1ous_index::compress_container(data)
        .ok_or_else(|| PyValueError::new_err("invalid or corrupted container"))?;
    Ok(PyBytes::new_bound(py, &out).unbind())
}

/// Decompress any zlib-compressed record payloads in `data` back to uncompressed records (`flags = 0`).
#[pyfunction]
fn decompress_container(py: Python<'_>, data: &[u8]) -> PyResult<Py<PyBytes>> {
    let out = kur1ous_index::decompress_container(data)
        .ok_or_else(|| PyValueError::new_err("invalid or corrupted container"))?;
    Ok(PyBytes::new_bound(py, &out).unbind())
}

/// The named per-vertex attributes a geometry blob carries: `[(name, width, data)]`.
///
/// Empty for a geometry written before the section existed, which is why this is a separate call:
/// `decode_geometry_full` keeps its five-value shape.
#[pyfunction]
fn decode_geometry_attributes(data: &[u8]) -> PyResult<Vec<(String, u32, Vec<f32>)>> {
    let geometry = kur1ous_geometry::Geometry::decode(data).map_err(value_err)?;
    Ok(geometry
        .attributes
        .unwrap_or_default()
        .into_iter()
        .map(|attribute| (attribute.name, attribute.width, attribute.data))
        .collect())
}

/// Optional per-corner shading normals in scene space as a flat XYZ list, or `None`.
#[pyfunction]
fn decode_geometry_normals(data: &[u8], scene_up: &str) -> PyResult<Option<Vec<f32>>> {
    let geometry = kur1ous_geometry::Geometry::decode(data).map_err(value_err)?;
    Ok(geometry.corner_normals.map(|normals| {
        let mut out = Vec::with_capacity(normals.len() * 3);
        for n in normals {
            let (x, y, z) = canonical_to_scene(n[0], n[1], n[2], scene_up);
            out.push(x);
            out.push(y);
            out.push(z);
        }
        out
    }))
}

/// Optional named per-corner UV sets beyond `corner_uvs`: `[(name, flat_uvs)]`.
#[pyfunction]
fn decode_geometry_uv_sets(data: &[u8]) -> PyResult<Vec<(String, Vec<f32>)>> {
    let geometry = kur1ous_geometry::Geometry::decode(data).map_err(value_err)?;
    Ok(geometry
        .uv_sets
        .unwrap_or_default()
        .into_iter()
        .map(|set| (set.name, set.uvs.into_iter().flatten().collect()))
        .collect())
}


/// Wrap KTX2 bytes in a `.krstx` container. Returns the container bytes.
#[pyfunction]
fn encode_texture(py: Python<'_>, data: &[u8]) -> PyResult<Py<PyBytes>> {
    let bytes = kur1ous_texture::encode(data).map_err(value_err)?;
    Ok(PyBytes::new_bound(py, &bytes).unbind())
}

/// Read the KTX2 bytes back out of a `.krstx` container.
#[pyfunction]
fn decode_texture(data: &[u8]) -> PyResult<Vec<u8>> {
    kur1ous_texture::decode(data).map_err(value_err)
}
