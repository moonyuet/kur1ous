//! Geometry codec for the `.krsgeo` sidecar.
//!
//! Two encodings of the same canonical geometry (right-handed, Y-up, meters):
//! - **ASCII** — compact JSON, human-readable and diffable.
//! - **binary** — a `KRSG`-magic blob of little-endian `f32`/`u32` data.
//!
//! [`Geometry::decode`] auto-detects the encoding from the leading bytes.

use serde::{Deserialize, Serialize};

/// Magic prefix for the binary encoding.
pub const BINARY_MAGIC: [u8; 4] = *b"KRSG";
/// Binary format version.
pub const BINARY_VERSION: u8 = 1;

/// Canonical geometry: right-handed, Y-up, meters.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Geometry {
    pub up_axis: String,
    pub units: String,
    pub verts: Vec<[f32; 3]>,
    pub polys: Vec<Vec<u32>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub corner_uvs: Option<Vec<[f32; 2]>>,
    /// One material-slot index per polygon, parallel to [`Self::polys`].
    ///
    /// This is what makes a multi-slot model round-trip: the `.krsm` lists the
    /// slot *names*, and this says which faces use which. `None` means the
    /// assignment was never recorded, which every reader treats as "all faces use
    /// slot 0".
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub face_slots: Option<Vec<u16>>,
    /// Skin weights: which joints drive each vertex, and how strongly.
    ///
    /// Joints are carried **by name**, not as indices into a rig, so a bound mesh can be read
    /// without the rig present — and `.krsm`'s optional `rig` reference stays a hint rather than a
    /// dependency. `influences` is carried rather than assumed: four today, and a reader that
    /// hard-codes four would misread the next version.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub weights: Option<Weights>,
    /// Named per-vertex attributes, when recorded: velocity (width 3), seeds (width 1), or what a
    /// later producer adds. The section is **self-describing** (name, width, floats), so a new
    /// attribute needs no flag bit of its own; bit 3 announces the section, and a reader that
    /// predates it refuses the file rather than misreading the bytes after it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub attributes: Option<Vec<Attribute>>,
    /// Per-corner shading normals in canonical space (one `[x, y, z]` per polygon index), bit 4.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub corner_normals: Option<Vec<[f32; 3]>>,
    /// Additional named per-corner UV sets beyond the primary `corner_uvs`, bit 5.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub uv_sets: Option<Vec<UvSet>>,
}

/// One named per-corner UV set: one `(u, v)` pair per polygon corner, in corner order.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct UvSet {
    /// Set name, unique within a geometry (for example `"map2"` or `"lightmap"`).
    pub name: String,
    /// `(u, v)` pairs matching the flattened polygon index order.
    pub uvs: Vec<[f32; 2]>,
}

/// One named per-vertex attribute: `width` floats per vertex, in vertex order.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Attribute {
    /// The attribute's name, unique within a geometry. `velocity` and `seed` are what the cache
    /// flow writes; the format does not close the list.
    pub name: String,
    /// Floats per vertex: 3 for velocity, 1 for a seed.
    pub width: u32,
    /// `width * vertex_count` floats, in vertex order.
    pub data: Vec<f32>,
}

/// Skin weights for one mesh: four influences per vertex, in vertex order.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Weights {
    /// The joints these indices refer to, by name.
    pub joints: Vec<String>,
    /// One joint index per influence, `influences` of them per vertex, parallel to `verts`.
    pub indices: Vec<u16>,
    /// The weight for each index, the same length as `indices`.
    pub weights: Vec<f32>,
    /// How many influences each vertex has. Four today.
    pub influences: u8,
}

impl Weights {
    /// Four influences per vertex — what every host in the family uses.
    pub const DEFAULT_INFLUENCES: u8 = 4;

    pub fn new(joints: Vec<String>, indices: Vec<u16>, weights: Vec<f32>) -> Self {
        Self {
            joints,
            indices,
            weights,
            influences: Self::DEFAULT_INFLUENCES,
        }
    }

    /// The joint index of one influence of one vertex.
    pub fn index(&self, vertex: usize, influence: usize) -> Option<u16> {
        if influence >= self.influences as usize {
            return None;
        }
        self.indices.get(vertex * self.influences as usize + influence).copied()
    }

    /// Whether every weight is zero, which states what an absent set states.
    pub fn is_all_zero(&self) -> bool {
        self.weights.iter().all(|weight| *weight == 0.0)
    }
}

impl Geometry {
    pub fn new(verts: Vec<[f32; 3]>, polys: Vec<Vec<u32>>) -> Self {
        Self {
            up_axis: "Y".into(),
            units: "meters".into(),
            verts,
            polys,
            corner_uvs: None,
            face_slots: None,
            weights: None,
            attributes: None,
            corner_normals: None,
            uv_sets: None,
        }
    }

    /// Check the invariants both encodings rely on.
    ///
    /// Both encoders call this, so the same geometry is either accepted by both
    /// or rejected by both: the choice of encoding must not decide whether data
    /// is storable. Rejecting non-finite coordinates matters most for ASCII —
    /// `serde_json` writes NaN/Infinity as `null`, producing a blob that cannot
    /// be decoded at all.
    pub fn validate(&self) -> Result<(), EncodeError> {
        let check_len = |what: &'static str, s: &str| -> Result<(), EncodeError> {
            let len = s.len();
            if len > u8::MAX as usize {
                return Err(EncodeError::StringTooLong { what, len });
            }
            Ok(())
        };
        check_len("up_axis", &self.up_axis)?;
        check_len("units", &self.units)?;
        for (index, vertex) in self.verts.iter().enumerate() {
            if !(vertex[0].is_finite() && vertex[1].is_finite() && vertex[2].is_finite()) {
                return Err(EncodeError::NonFinite {
                    what: "vertex",
                    index,
                });
            }
        }
        let corner_count: usize = self.polys.iter().map(Vec::len).sum();
        if let Some(uvs) = &self.corner_uvs {
            if uvs.len() != corner_count {
                return Err(EncodeError::CornerUvCount {
                    expected: corner_count,
                    found: uvs.len(),
                });
            }
            for (index, uv) in uvs.iter().enumerate() {
                if !(uv[0].is_finite() && uv[1].is_finite()) {
                    return Err(EncodeError::NonFinite {
                        what: "corner uv",
                        index,
                    });
                }
            }
        }
        if let Some(slots) = &self.face_slots {
            if slots.len() != self.polys.len() {
                return Err(EncodeError::FaceSlotCount {
                    expected: self.polys.len(),
                    found: slots.len(),
                });
            }
        }
        if let Some(weights) = &self.weights {
            // The section design exists to make these counts checkable, so they are checked on
            // both sides: a set that does not match the vertices would read against the wrong
            // ones, and one whose index is out of range names a joint that is not in the list.
            let expected = self.verts.len() * weights.influences as usize;
            if weights.indices.len() != expected {
                return Err(EncodeError::WeightCount {
                    what: "joint index",
                    expected,
                    found: weights.indices.len(),
                });
            }
            if weights.weights.len() != expected {
                return Err(EncodeError::WeightCount {
                    what: "weight",
                    expected,
                    found: weights.weights.len(),
                });
            }
            for (index, joint) in weights.indices.iter().enumerate() {
                if *joint as usize >= weights.joints.len() {
                    return Err(EncodeError::JointIndex {
                        index,
                        joint: *joint,
                        joints: weights.joints.len(),
                    });
                }
            }
            for joint in &weights.joints {
                if joint.len() > u8::MAX as usize {
                    return Err(EncodeError::StringTooLong {
                        what: "joint name",
                        len: joint.len(),
                    });
                }
            }
            for (index, weight) in weights.weights.iter().enumerate() {
                if !weight.is_finite() {
                    return Err(EncodeError::NonFinite {
                        what: "weight",
                        index,
                    });
                }
            }
        }
        if let Some(attributes) = &self.attributes {
            let mut seen: Vec<&str> = Vec::new();
            for attribute in attributes {
                if attribute.name.len() > u8::MAX as usize {
                    return Err(EncodeError::StringTooLong {
                        what: "attribute name",
                        len: attribute.name.len(),
                    });
                }
                if attribute.name.trim().is_empty() || seen.contains(&attribute.name.as_str()) {
                    return Err(EncodeError::AttributeName {
                        name: attribute.name.clone(),
                    });
                }
                seen.push(attribute.name.as_str());
                if attribute.width == 0 {
                    return Err(EncodeError::AttributeWidth {
                        name: attribute.name.clone(),
                    });
                }
                let expected = self.verts.len() * attribute.width as usize;
                if attribute.data.len() != expected {
                    return Err(EncodeError::AttributeCount {
                        name: attribute.name.clone(),
                        expected,
                        found: attribute.data.len(),
                    });
                }
                for (index, value) in attribute.data.iter().enumerate() {
                    if !value.is_finite() {
                        return Err(EncodeError::NonFinite {
                            what: "attribute",
                            index,
                        });
                    }
                }
            }
        }
        if let Some(normals) = &self.corner_normals {
            if normals.len() != corner_count {
                return Err(EncodeError::CornerNormalCount {
                    expected: corner_count,
                    found: normals.len(),
                });
            }
            for (index, n) in normals.iter().enumerate() {
                if !(n[0].is_finite() && n[1].is_finite() && n[2].is_finite()) {
                    return Err(EncodeError::NonFinite {
                        what: "corner normal",
                        index,
                    });
                }
            }
        }
        if let Some(uv_sets) = &self.uv_sets {
            let mut seen: Vec<&str> = Vec::new();
            for set in uv_sets {
                if set.name.len() > u8::MAX as usize {
                    return Err(EncodeError::StringTooLong {
                        what: "uv set name",
                        len: set.name.len(),
                    });
                }
                if set.name.trim().is_empty() || seen.contains(&set.name.as_str()) {
                    return Err(EncodeError::UvSetName {
                        name: set.name.clone(),
                    });
                }
                seen.push(set.name.as_str());
                if set.uvs.len() != corner_count {
                    return Err(EncodeError::UvSetCount {
                        name: set.name.clone(),
                        expected: corner_count,
                        found: set.uvs.len(),
                    });
                }
                for (index, uv) in set.uvs.iter().enumerate() {
                    if !(uv[0].is_finite() && uv[1].is_finite()) {
                        return Err(EncodeError::NonFinite {
                            what: "uv_set coordinate",
                            index,
                        });
                    }
                }
            }
        }
        Ok(())
    }

    /// Drop metadata that says nothing.
    ///
    /// An all-zero `face_slots` states exactly what an absent one does, so it is
    /// removed: two callers describing the same assignment then produce the same
    /// content address rather than two.
    pub fn normalized(mut self) -> Self {
        let redundant = match &self.face_slots {
            Some(slots) => slots.iter().all(|slot| *slot == 0),
            None => false,
        };
        if redundant {
            self.face_slots = None;
        }
        // An all-zero weight set says the same as an absent one: nothing is driven.
        if self.weights.as_ref().is_some_and(Weights::is_all_zero) {
            self.weights = None;
        }
        // An empty section list says the same as no section at all; a caller passing `[]`
        // should bake the same geometry (and address) as one passing nothing.
        if self.attributes.as_ref().is_some_and(|attributes| attributes.is_empty()) {
            self.attributes = None;
        }
        if self.uv_sets.as_ref().is_some_and(|uv_sets| uv_sets.is_empty()) {
            self.uv_sets = None;
        }
        self
    }

    /// ASCII (JSON) encoding — deterministic, readable.
    ///
    /// Fallible: it refuses geometry JSON cannot represent instead of writing a
    /// blob that fails to decode later.
    pub fn encode_ascii(&self) -> Result<Vec<u8>, EncodeError> {
        self.validate()?;
        Ok(serde_json::to_vec(self).expect("geometry serialization cannot fail"))
    }

    /// Binary encoding — compact little-endian `f32`/`u32` blobs.
    ///
    /// Sections are append-only: `face_slots` follows the corner-UV section and is
    /// announced by flag bit 1, so a reader that predates it sees the flags it
    /// knows and ignores the trailing bytes.
    pub fn encode_binary(&self) -> Result<Vec<u8>, EncodeError> {
        self.validate()?;
        let index_count: usize = self.polys.iter().map(Vec::len).sum();
        let mut out = Vec::with_capacity(
            12 + self.verts.len() * 12
                + (self.polys.len() + 1) * 4
                + index_count * 4
                + self.face_slots.as_ref().map_or(0, |slots| slots.len() * 2)
                + self.weights.as_ref().map_or(0, |weights| {
                    weights.indices.len() * 2 + weights.weights.len() * 4
                }),
        );
        out.extend_from_slice(&BINARY_MAGIC);
        out.push(BINARY_VERSION);
        out.push(
            u8::from(self.corner_uvs.is_some())
                | (u8::from(self.face_slots.is_some()) << 1)
                | (u8::from(self.weights.is_some()) << 2)
                | (u8::from(self.attributes.is_some()) << 3)
                | (u8::from(self.corner_normals.is_some()) << 4)
                | (u8::from(self.uv_sets.is_some()) << 5),
        );
        put_str(&mut out, &self.up_axis);
        put_str(&mut out, &self.units);
        put_u32(&mut out, self.verts.len() as u32);
        put_u32(&mut out, self.polys.len() as u32);
        put_u32(&mut out, index_count as u32);

        for v in &self.verts {
            put_f32(&mut out, v[0]);
            put_f32(&mut out, v[1]);
            put_f32(&mut out, v[2]);
        }
        let mut offset = 0u32;
        put_u32(&mut out, 0);
        for poly in &self.polys {
            offset += poly.len() as u32;
            put_u32(&mut out, offset);
        }
        for poly in &self.polys {
            for &idx in poly {
                put_u32(&mut out, idx);
            }
        }
        if let Some(corner_uvs) = &self.corner_uvs {
            for uv in corner_uvs {
                put_f32(&mut out, uv[0]);
                put_f32(&mut out, uv[1]);
            }
        }
        if let Some(face_slots) = &self.face_slots {
            for slot in face_slots {
                put_u16(&mut out, *slot);
            }
        }
        // Weights are the third section and go last, so a reader that knows bits 0 and 1 sees
        // everything it understands before the bytes it does not.
        if let Some(weights) = &self.weights {
            out.push(weights.influences);
            put_u32(&mut out, weights.joints.len() as u32);
            for joint in &weights.joints {
                put_str(&mut out, joint);
            }
            for index in &weights.indices {
                put_u16(&mut out, *index);
            }
            for weight in &weights.weights {
                put_f32(&mut out, *weight);
            }
        }
        if let Some(attributes) = &self.attributes {
            put_u32(&mut out, attributes.len() as u32);
            for attribute in attributes {
                put_str(&mut out, &attribute.name);
                put_u32(&mut out, attribute.width);
                for value in &attribute.data {
                    put_f32(&mut out, *value);
                }
            }
        }
        if let Some(normals) = &self.corner_normals {
            for n in normals {
                put_f32(&mut out, n[0]);
                put_f32(&mut out, n[1]);
                put_f32(&mut out, n[2]);
            }
        }
        if let Some(uv_sets) = &self.uv_sets {
            put_u32(&mut out, uv_sets.len() as u32);
            for set in uv_sets {
                put_str(&mut out, &set.name);
                for uv in &set.uvs {
                    put_f32(&mut out, uv[0]);
                    put_f32(&mut out, uv[1]);
                }
            }
        }

        Ok(out)
    }

    /// Encode with the given encoding (`"ascii"` or `"binary"`).
    pub fn encode(&self, encoding: &str) -> Result<Vec<u8>, EncodeError> {
        match encoding {
            "ascii" => self.encode_ascii(),
            "binary" => self.encode_binary(),
            other => Err(EncodeError::UnknownEncoding(other.to_string())),
        }
    }

    /// Decode either encoding, auto-detected from the leading bytes.
    pub fn decode(bytes: &[u8]) -> Result<Self, DecodeError> {
        if bytes.len() >= 4 && bytes[..4] == BINARY_MAGIC {
            Self::decode_binary(bytes)
        } else {
            Ok(serde_json::from_slice(bytes)?)
        }
    }

    fn decode_binary(bytes: &[u8]) -> Result<Self, DecodeError> {
        let mut p = 0usize;
        if bytes.get(p..p + 4) != Some(&BINARY_MAGIC[..]) {
            return Err(DecodeError::BadMagic);
        }
        p += 4;
        let version = *bytes.get(p).ok_or(DecodeError::Truncated)?;
        p += 1;
        if version != BINARY_VERSION {
            return Err(DecodeError::UnsupportedVersion(version));
        }
        let flags = *bytes.get(p).ok_or(DecodeError::Truncated)?;
        p += 1;
        if flags & !0b11_1111 != 0 {
            return Err(DecodeError::BadFlags);
        }

        let up_axis = read_str(bytes, &mut p)?;
        let units = read_str(bytes, &mut p)?;
        let vert_count = read_u32(bytes, &mut p)? as usize;
        let poly_count = read_u32(bytes, &mut p)? as usize;
        let index_count = read_u32(bytes, &mut p)? as usize;

        check_remaining(bytes, p, vert_count, 12)?;
        let mut verts = Vec::with_capacity(vert_count);
        for _ in 0..vert_count {
            verts.push([
                read_f32(bytes, &mut p)?,
                read_f32(bytes, &mut p)?,
                read_f32(bytes, &mut p)?,
            ]);
        }
        let offset_count = poly_count.checked_add(1).ok_or(DecodeError::Truncated)?;
        check_remaining(bytes, p, offset_count, 4)?;
        let mut offsets = Vec::with_capacity(offset_count);
        for _ in 0..offset_count {
            offsets.push(read_u32(bytes, &mut p)? as usize);
        }
        check_remaining(bytes, p, index_count, 4)?;
        let mut indices = Vec::with_capacity(index_count);
        for _ in 0..index_count {
            indices.push(read_u32(bytes, &mut p)?);
        }

        let mut polys = Vec::with_capacity(poly_count);
        for i in 0..poly_count {
            let start = offsets[i];
            let end = *offsets.get(i + 1).ok_or(DecodeError::Truncated)?;
            if start > end || end > indices.len() {
                return Err(DecodeError::BadOffsets);
            }
            polys.push(indices[start..end].to_vec());
        }
        let corner_uvs = if flags & 1 != 0 {
            check_remaining(bytes, p, index_count, 8)?;
            let mut uvs = Vec::with_capacity(index_count);
            for _ in 0..index_count {
                uvs.push([read_f32(bytes, &mut p)?, read_f32(bytes, &mut p)?]);
            }
            Some(uvs)
        } else {
            None
        };
        let face_slots = if flags & 0b10 != 0 {
            check_remaining(bytes, p, poly_count, 2)?;
            let mut slots = Vec::with_capacity(poly_count);
            for _ in 0..poly_count {
                slots.push(read_u16(bytes, &mut p)?);
            }
            Some(slots)
        } else {
            None
        };
        let weights = if flags & 0b100 != 0 {
            let influences = *bytes.get(p).ok_or(DecodeError::Truncated)?;
            p += 1;
            let joint_count = read_u32(bytes, &mut p)? as usize;
            check_remaining(bytes, p, joint_count, 1)?;
            let mut joints = Vec::with_capacity(joint_count);
            for _ in 0..joint_count {
                joints.push(read_str(bytes, &mut p)?);
            }
            let count = vert_count
                .checked_mul(influences as usize)
                .ok_or(DecodeError::Truncated)?;
            check_remaining(bytes, p, count, 6)?;
            let mut indices = Vec::with_capacity(count);
            for _ in 0..count {
                indices.push(read_u16(bytes, &mut p)?);
            }
            let mut weights = Vec::with_capacity(count);
            for _ in 0..count {
                weights.push(read_f32(bytes, &mut p)?);
            }
            // Checked here as well as on the way out: a file can be written by something other
            // than this encoder, and an index that names no joint is worse than a refusal.
            for (index, joint) in indices.iter().enumerate() {
                if *joint as usize >= joints.len() {
                    return Err(DecodeError::JointIndex {
                        index,
                        joint: *joint,
                        joints: joints.len(),
                    });
                }
            }
            Some(Weights {
                joints,
                indices,
                weights,
                influences,
            })
        } else {
            None
        };
        let attributes = if flags & 0b1000 != 0 {
            let count = read_u32(bytes, &mut p)? as usize;
            check_remaining(bytes, p, count, 5)?;
            let mut attributes = Vec::with_capacity(count);
            for _ in 0..count {
                let name = read_str(bytes, &mut p)?;
                let width = read_u32(bytes, &mut p)?;
                let data_count = vert_count
                    .checked_mul(width as usize)
                    .ok_or(DecodeError::Truncated)?;
                check_remaining(bytes, p, data_count, 4)?;
                let mut data = Vec::with_capacity(data_count);
                for _ in 0..data_count {
                    data.push(read_f32(bytes, &mut p)?);
                }
                attributes.push(Attribute { name, width, data });
            }
            Some(attributes)
        } else {
            None
        };
        let corner_normals = if flags & 0b1_0000 != 0 {
            check_remaining(bytes, p, index_count, 12)?;
            let mut normals = Vec::with_capacity(index_count);
            for _ in 0..index_count {
                normals.push([
                    read_f32(bytes, &mut p)?,
                    read_f32(bytes, &mut p)?,
                    read_f32(bytes, &mut p)?,
                ]);
            }
            Some(normals)
        } else {
            None
        };
        let uv_sets = if flags & 0b10_0000 != 0 {
            let count = read_u32(bytes, &mut p)? as usize;
            check_remaining(bytes, p, count, 1)?;
            let mut sets = Vec::with_capacity(count);
            for _ in 0..count {
                let name = read_str(bytes, &mut p)?;
                check_remaining(bytes, p, index_count, 8)?;
                let mut uvs = Vec::with_capacity(index_count);
                for _ in 0..index_count {
                    uvs.push([read_f32(bytes, &mut p)?, read_f32(bytes, &mut p)?]);
                }
                sets.push(UvSet { name, uvs });
            }
            Some(sets)
        } else {
            None
        };
        Ok(Self {
            up_axis,
            units,
            verts,
            polys,
            corner_uvs,
            face_slots,
            weights,
            attributes,
            corner_normals,
            uv_sets,
        })
    }
}

#[derive(Debug)]
pub enum EncodeError {
    UnknownEncoding(String),
    /// A string exceeds the 255-byte binary length prefix.
    StringTooLong { what: &'static str, len: usize },
    /// A coordinate JSON cannot represent (NaN or Infinity).
    NonFinite { what: &'static str, index: usize },
    /// `corner_uvs` must hold exactly one U/V pair per polygon index.
    CornerUvCount { expected: usize, found: usize },
    /// `face_slots` must hold exactly one slot index per polygon.
    FaceSlotCount { expected: usize, found: usize },
    /// `weights` must hold one entry per vertex per influence.
    WeightCount {
        what: &'static str,
        expected: usize,
        found: usize,
    },
    /// A weight index names a joint the set does not list.
    JointIndex {
        index: usize,
        joint: u16,
        joints: usize,
    },
    /// A per-vertex attribute has no name, or repeats one.
    AttributeName { name: String },
    /// A per-vertex attribute needs at least one float per vertex.
    AttributeWidth { name: String },
    /// An attribute's data does not cover every vertex at its width.
    AttributeCount {
        name: String,
        expected: usize,
        found: usize,
    },
    /// `corner_normals` must hold one `[x, y, z]` normal per polygon index.
    CornerNormalCount { expected: usize, found: usize },
    /// A UV set has an empty or duplicate name.
    UvSetName { name: String },
    /// A UV set must hold one U/V pair per polygon index.
    UvSetCount {
        name: String,
        expected: usize,
        found: usize,
    },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::AttributeName { name } => {
                write!(f, "attribute name {name:?} is empty or repeated")
            }
            Self::AttributeWidth { name } => write!(f, "attribute {name:?} has no width"),
            Self::AttributeCount { name, expected, found } => write!(
                f,
                "attribute {name:?} covers {found} values, expected {expected}"
            ),
            Self::UnknownEncoding(e) => write!(f, "unknown geometry encoding: {e}"),
            Self::StringTooLong { what, len } => write!(
                f,
                "{what} is {len} bytes, exceeding the 255-byte binary limit"
            ),
            Self::NonFinite { what, index } => write!(
                f,
                "{what} {index} is not finite (NaN or Infinity); geometry must be finite to encode"
            ),
            Self::CornerUvCount { expected, found } => write!(
                f,
                "corner UV count mismatch: expected one U/V pair per polygon index \
                 ({expected}), found {found}"
            ),
            Self::FaceSlotCount { expected, found } => write!(
                f,
                "face slot count mismatch: expected one material slot index per polygon \
                 ({expected}), found {found}"
            ),
            Self::WeightCount {
                what,
                expected,
                found,
            } => write!(
                f,
                "{what} count mismatch: expected one entry per vertex per influence \
                 ({expected}), found {found}"
            ),
            Self::JointIndex {
                index,
                joint,
                joints,
            } => write!(
                f,
                "weight {index} names joint {joint}, but the set lists {joints} joints"
            ),
            Self::CornerNormalCount { expected, found } => write!(
                f,
                "corner normal count mismatch: expected one normal per polygon index \
                 ({expected}), found {found}"
            ),
            Self::UvSetName { name } => {
                write!(f, "uv set name {name:?} is empty or repeated")
            }
            Self::UvSetCount {
                name,
                expected,
                found,
            } => write!(
                f,
                "uv set {name:?} covers {found} entries, expected {expected}"
            ),
        }
    }
}

impl std::error::Error for EncodeError {}

#[derive(Debug)]
pub enum DecodeError {
    BadMagic,
    Truncated,
    UnsupportedVersion(u8),
    BadFlags,
    BadOffsets,
    /// A weight index names a joint the set does not list.
    JointIndex {
        index: usize,
        joint: u16,
        joints: usize,
    },
    BadUtf8,
    Json(serde_json::Error),
}

impl std::fmt::Display for DecodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::BadMagic => write!(f, "not a geometry blob (bad magic)"),
            Self::Truncated => write!(f, "truncated geometry blob"),
            Self::UnsupportedVersion(v) => write!(f, "unsupported geometry version {v}"),
            Self::BadFlags => write!(f, "unsupported geometry flags"),
            Self::BadOffsets => write!(f, "invalid polygon offsets"),
            Self::JointIndex {
                index,
                joint,
                joints,
            } => write!(
                f,
                "weight {index} names joint {joint}, but the set lists {joints} joints"
            ),
            Self::BadUtf8 => write!(f, "invalid UTF-8 in geometry metadata"),
            Self::Json(e) => write!(f, "invalid geometry JSON: {e}"),
        }
    }
}

impl std::error::Error for DecodeError {}

impl From<serde_json::Error> for DecodeError {
    fn from(e: serde_json::Error) -> Self {
        Self::Json(e)
    }
}

fn put_u16(out: &mut Vec<u8>, v: u16) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn put_u32(out: &mut Vec<u8>, v: u32) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn put_f32(out: &mut Vec<u8>, v: f32) {
    out.extend_from_slice(&v.to_le_bytes());
}

fn put_str(out: &mut Vec<u8>, s: &str) {
    let bytes = s.as_bytes();
    out.push(bytes.len() as u8);
    out.extend_from_slice(bytes);
}

fn check_remaining(
    bytes: &[u8],
    pos: usize,
    count: usize,
    item_bytes: usize,
) -> Result<(), DecodeError> {
    let needed = count
        .checked_mul(item_bytes)
        .ok_or(DecodeError::Truncated)?;
    let remaining = bytes.len().saturating_sub(pos);
    if needed > remaining {
        return Err(DecodeError::Truncated);
    }
    Ok(())
}

fn read_u16(bytes: &[u8], p: &mut usize) -> Result<u16, DecodeError> {
    let end = p.checked_add(2).ok_or(DecodeError::Truncated)?;
    let s = bytes.get(*p..end).ok_or(DecodeError::Truncated)?;
    *p = end;
    Ok(u16::from_le_bytes(s.try_into().expect("2 bytes")))
}

fn read_u32(bytes: &[u8], p: &mut usize) -> Result<u32, DecodeError> {
    let end = p.checked_add(4).ok_or(DecodeError::Truncated)?;
    let s = bytes.get(*p..end).ok_or(DecodeError::Truncated)?;
    *p = end;
    Ok(u32::from_le_bytes(s.try_into().expect("4 bytes")))
}

fn read_f32(bytes: &[u8], p: &mut usize) -> Result<f32, DecodeError> {
    let end = p.checked_add(4).ok_or(DecodeError::Truncated)?;
    let s = bytes.get(*p..end).ok_or(DecodeError::Truncated)?;
    *p = end;
    Ok(f32::from_le_bytes(s.try_into().expect("4 bytes")))
}

fn read_str(bytes: &[u8], p: &mut usize) -> Result<String, DecodeError> {
    let len = *bytes.get(*p).ok_or(DecodeError::Truncated)? as usize;
    let start = p.checked_add(1).ok_or(DecodeError::Truncated)?;
    let end = start.checked_add(len).ok_or(DecodeError::Truncated)?;
    let s = bytes.get(start..end).ok_or(DecodeError::Truncated)?;
    *p = end;
    String::from_utf8(s.to_vec()).map_err(|_| DecodeError::BadUtf8)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Geometry {
        Geometry::new(
            vec![
                [0.0f32, 0.0, 0.0],
                [1.0, 0.0, 0.0],
                [1.0, 1.0, 0.0],
                [0.0, 1.0, 0.0],
            ],
            vec![vec![0, 1, 2, 3]],
        )
    }

    fn ascii(g: &Geometry) -> Vec<u8> {
        g.encode_ascii().expect("ascii encodes")
    }

    fn binary(g: &Geometry) -> Vec<u8> {
        g.encode_binary().expect("binary encodes")
    }

    #[test]
    fn ascii_round_trips() {
        let g = sample();
        assert_eq!(Geometry::decode(&ascii(&g)).unwrap(), g);
    }

    #[test]
    fn binary_round_trips() {
        let g = sample();
        let bytes = binary(&g);
        assert!(bytes.starts_with(&BINARY_MAGIC));
        assert_eq!(Geometry::decode(&bytes).unwrap(), g);
    }

    #[test]
    fn both_encodings_decode_to_the_same_geometry() {
        let mut g = sample();
        g.corner_uvs = Some(vec![[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]);
        assert_eq!(
            Geometry::decode(&ascii(&g)).unwrap(),
            Geometry::decode(&binary(&g)).unwrap()
        );
    }

    #[test]
    fn corner_uvs_round_trip_in_both_encodings() {
        let mut g = sample();
        g.corner_uvs = Some(vec![[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]);
        assert_eq!(Geometry::decode(&ascii(&g)).unwrap(), g);
        assert_eq!(Geometry::decode(&binary(&g)).unwrap(), g);
    }

    #[test]
    fn awkward_floats_survive_both_round_trips_exactly() {
        // JSON must not lose f32 precision: shortest-round-trip formatting only.
        let values = [
            0.1f32,
            1.0 / 3.0,
            f32::MIN_POSITIVE,
            f32::from_bits(1), // smallest subnormal
            f32::MAX,
            f32::MIN,
            -0.0,
            1.0e-30,
        ];
        let verts: Vec<[f32; 3]> = values.iter().map(|&v| [v, -v, v]).collect();
        let g = Geometry::new(verts, vec![vec![0, 1, 2]]);

        let from_ascii = Geometry::decode(&ascii(&g)).unwrap();
        let from_binary = Geometry::decode(&binary(&g)).unwrap();
        assert_eq!(from_ascii.verts, g.verts, "ascii changed the values");
        for (a, b) in from_ascii.verts.iter().zip(from_binary.verts.iter()) {
            for (x, y) in a.iter().zip(b.iter()) {
                assert_eq!(x.to_bits(), y.to_bits(), "codecs disagree");
            }
        }
    }

    #[test]
    fn rejects_non_finite_coordinates_in_both_encodings() {
        for bad in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY] {
            let mut verts = sample().verts;
            verts.push([bad, 0.0, 0.0]);
            let g = Geometry::new(verts, vec![vec![0, 1, 2]]);
            // ASCII used to write `null` here, producing an undecodable blob.
            assert!(matches!(
                g.encode_ascii(),
                Err(EncodeError::NonFinite { what: "vertex", index: 4 })
            ));
            assert!(matches!(
                g.encode_binary(),
                Err(EncodeError::NonFinite { what: "vertex", index: 4 })
            ));
            assert!(g.encode("ascii").is_err());
            assert!(g.encode("binary").is_err());
        }
    }

    #[test]
    fn rejects_non_finite_corner_uvs() {
        let mut g = sample();
        g.corner_uvs = Some(vec![[0.0, f32::NAN], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]);
        assert!(matches!(
            g.encode_ascii(),
            Err(EncodeError::NonFinite {
                what: "corner uv",
                index: 0
            })
        ));
        assert!(g.encode_binary().is_err());
    }

    #[test]
    fn rejects_corner_uv_count_mismatch() {
        let mut g = sample(); // one quad => four corners
        g.corner_uvs = Some(vec![[0.0, 0.0]; 3]);
        assert!(matches!(
            g.encode_ascii(),
            Err(EncodeError::CornerUvCount {
                expected: 4,
                found: 3
            })
        ));
        g.corner_uvs = Some(vec![[0.0, 0.0]; 5]);
        assert!(matches!(
            g.encode_binary(),
            Err(EncodeError::CornerUvCount {
                expected: 4,
                found: 5
            })
        ));
    }

    #[test]
    fn empty_geometry_encodes_and_decodes() {
        let g = Geometry::new(Vec::new(), Vec::new());
        assert_eq!(Geometry::decode(&ascii(&g)).unwrap(), g);
        assert_eq!(Geometry::decode(&binary(&g)).unwrap(), g);
    }

    #[test]
    fn old_json_without_uvs_and_old_binary_still_decode() {
        let g = sample();
        let json = String::from_utf8(ascii(&g)).unwrap();
        assert!(!json.contains("corner_uvs"));
        assert!(!json.contains("face_slots"));
        let from_json = Geometry::decode(json.as_bytes()).unwrap();
        assert_eq!(from_json.corner_uvs, None);
        assert_eq!(from_json.face_slots, None);
        let from_binary = Geometry::decode(&binary(&g)).unwrap();
        assert_eq!(from_binary.corner_uvs, None);
        assert_eq!(from_binary.face_slots, None);
    }

    #[test]
    fn rejects_truncated_uvs() {
        let mut g = sample();
        g.corner_uvs = Some(vec![[0.0, 0.0]; 4]);
        let mut bytes = binary(&g);
        bytes.truncate(bytes.len() - 4);
        assert!(matches!(Geometry::decode(&bytes), Err(DecodeError::Truncated)));
    }

    #[test]
    fn auto_detect() {
        let g = sample();
        assert_eq!(Geometry::decode(&ascii(&g)).unwrap(), g);
        assert_eq!(Geometry::decode(&binary(&g)).unwrap(), g);
    }

    #[test]
    fn rejects_junk() {
        assert!(matches!(
            Geometry::decode(b"not geometry"),
            Err(DecodeError::Json(_))
        ));
        let truncated = [b'K', b'R', b'S', b'G', 1, 0];
        assert!(Geometry::decode(&truncated).is_err());
    }

    #[test]
    fn face_slots_round_trip_in_both_encodings() {
        let mut g = sample();
        g.polys = vec![vec![0, 1, 2], vec![0, 2, 3]];
        g.face_slots = Some(vec![0, 1]);
        let from_ascii = Geometry::decode(&ascii(&g)).unwrap();
        let from_binary = Geometry::decode(&binary(&g)).unwrap();
        assert_eq!(from_ascii, g);
        assert_eq!(from_binary, g);
        assert_eq!(from_ascii.face_slots.as_deref(), Some(&[0u16, 1u16][..]));
    }

    #[test]
    fn face_slots_are_the_last_section_so_older_readers_ignore_them() {
        let mut g = sample();
        g.corner_uvs = Some(vec![[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]);
        g.face_slots = Some(vec![3]);
        let with_slots = binary(&g);
        let without = binary(&Geometry {
            face_slots: None,
            ..g.clone()
        });
        assert_eq!(with_slots.len(), without.len() + 2, "two bytes per polygon");

        // Take the view a reader from before face slots had: flags bit 1 cleared
        // and the trailing section removed. Everything it knows about must still
        // decode, which is what keeps this change append-only.
        let mut legacy = with_slots.clone();
        assert_eq!(legacy[5] & 0b11, 0b11, "uvs and face slots announced");
        legacy[5] &= 0b01;
        legacy.truncate(legacy.len() - 2);
        let decoded = Geometry::decode(&legacy).expect("legacy view still decodes");
        assert_eq!(decoded.face_slots, None);
        assert_eq!(decoded.corner_uvs, g.corner_uvs);
        assert_eq!(decoded.polys, g.polys);
    }

    #[test]
    fn rejects_face_slot_count_mismatch() {
        let mut g = sample(); // one quad => exactly one slot index
        g.face_slots = Some(vec![0, 1]);
        assert!(matches!(
            g.encode_ascii(),
            Err(EncodeError::FaceSlotCount {
                expected: 1,
                found: 2
            })
        ));
        assert!(g.encode_binary().is_err());
    }

    #[test]
    fn all_zero_face_slots_normalise_away() {
        let mut g = sample();
        g.face_slots = Some(vec![0]);
        let normalised = g.clone().normalized();
        assert_eq!(normalised.face_slots, None);
        // Recording "every face uses slot 0" must hash like not recording it.
        assert_eq!(
            binary(&normalised),
            binary(&Geometry::new(sample().verts, sample().polys))
        );

        g.face_slots = Some(vec![1]);
        assert_eq!(g.clone().normalized().face_slots, Some(vec![1]));
    }
}


#[cfg(test)]
mod attribute_tests {
    use super::*;

    fn geometry(attributes: Option<Vec<Attribute>>) -> Geometry {
        Geometry {
            up_axis: "Y".to_string(),
            units: "m".to_string(),
            verts: vec![[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
            polys: vec![vec![0, 1, 0]],
            corner_uvs: None,
            face_slots: None,
            weights: None,
            attributes,
            corner_normals: None,
            uv_sets: None,
        }
    }

    #[test]
    fn per_vertex_attributes_round_trip_behind_bit_three() {
        let attributes = vec![
            Attribute {
                name: "velocity".to_string(),
                width: 3,
                data: vec![0.0, 0.0, 0.0, 1.0, 0.0, 0.0],
            },
            Attribute {
                name: "seed".to_string(),
                width: 1,
                data: vec![0.5, 0.75],
            },
        ];
        let original = geometry(Some(attributes));
        let bytes = original.encode_binary().expect("encodes");
        assert_eq!(bytes[5] & 0b1000, 0b1000, "bit 3 announces the section");
        assert_eq!(Geometry::decode(&bytes).expect("decodes"), original);

        let plain = geometry(None);
        assert_eq!(plain.encode_binary().expect("encodes")[5] & 0b1000, 0);
        assert_eq!(
            Geometry::decode(&plain.encode_binary().expect("encodes")).expect("decodes"),
            plain
        );
    }

    #[test]
    fn an_attribute_must_cover_every_vertex() {
        let wrong = geometry(Some(vec![Attribute {
            name: "velocity".to_string(),
            width: 3,
            data: vec![0.0; 5],
        }]));
        assert!(matches!(
            wrong.encode_binary().unwrap_err(),
            EncodeError::AttributeCount {
                expected: 6,
                found: 5,
                ..
            }
        ));
    }

    #[test]
    fn attribute_names_must_be_present_and_unique() {
        for name in ["", "velocity"] {
            let attributes = vec![
                Attribute {
                    name: name.to_string(),
                    width: 1,
                    data: vec![0.0, 0.0],
                },
                Attribute {
                    name: "velocity".to_string(),
                    width: 1,
                    data: vec![0.0, 0.0],
                },
            ];
            assert!(matches!(
                geometry(Some(attributes)).encode_binary().unwrap_err(),
                EncodeError::AttributeName { .. }
            ));
        }
    }

    #[test]
    fn a_reader_that_does_not_know_the_bit_refuses_the_file() {
        let mut bytes = geometry(Some(vec![Attribute {
            name: "velocity".to_string(),
            width: 3,
            data: vec![0.0; 6],
        }]))
        .encode_binary()
        .expect("encodes");
        bytes[5] |= 0b100_0000;
        assert!(matches!(
            Geometry::decode(&bytes),
            Err(DecodeError::BadFlags)
        ));
    }

    #[test]
    fn truncated_counts_do_not_oom() {
        let mut header = Vec::new();
        header.extend_from_slice(&BINARY_MAGIC);
        header.push(BINARY_VERSION);
        header.push(0);
        put_str(&mut header, "Y");
        put_str(&mut header, "meters");

        // Huge vert_count / poly_count / index_count with no payload must fail cleanly.
        for counts in [
            [u32::MAX, 0, 0],
            [0, u32::MAX, 0],
            [0, 0, u32::MAX],
        ] {
            let mut blob = header.clone();
            for count in counts {
                put_u32(&mut blob, count);
            }
            assert!(matches!(Geometry::decode(&blob), Err(DecodeError::Truncated)));
        }

        // Huge attribute count / width in truncated blob.
        let base = Geometry::new(vec![[0.0, 0.0, 0.0]], vec![vec![0]])
            .encode_binary()
            .expect("encodes");
        let mut attr_count_overflow = base.clone();
        attr_count_overflow[5] |= 0b1000;
        put_u32(&mut attr_count_overflow, u32::MAX);
        assert!(matches!(
            Geometry::decode(&attr_count_overflow),
            Err(DecodeError::Truncated)
        ));

        let mut attr_width_overflow = base.clone();
        attr_width_overflow[5] |= 0b1000;
        put_u32(&mut attr_width_overflow, 1);
        put_str(&mut attr_width_overflow, "v");
        put_u32(&mut attr_width_overflow, u32::MAX);
        assert!(matches!(
            Geometry::decode(&attr_width_overflow),
            Err(DecodeError::Truncated)
        ));

        // Huge weights joint_count in truncated blob.
        let mut weights_overflow = base.clone();
        weights_overflow[5] |= 0b100;
        weights_overflow.push(4);
        put_u32(&mut weights_overflow, u32::MAX);
        assert!(matches!(
            Geometry::decode(&weights_overflow),
            Err(DecodeError::Truncated)
        ));

        // Huge uv_sets count in truncated blob.
        let mut uv_sets_overflow = base;
        uv_sets_overflow[5] |= 0b10_0000;
        put_u32(&mut uv_sets_overflow, u32::MAX);
        assert!(matches!(
            Geometry::decode(&uv_sets_overflow),
            Err(DecodeError::Truncated)
        ));
    }

    #[test]
    fn corner_normals_and_uv_sets_round_trip_in_both_encodings() {
        let mut g = geometry(None);
        g.corner_normals = Some(vec![[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]]);
        g.uv_sets = Some(vec![
            UvSet {
                name: "map2".to_string(),
                uvs: vec![[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]],
            },
            UvSet {
                name: "lightmap".to_string(),
                uvs: vec![[0.1, 0.1], [0.9, 0.1], [0.5, 0.9]],
            },
        ]);

        let binary = g.encode_binary().expect("binary encodes");
        let ascii = g.encode_ascii().expect("ascii encodes");
        assert_eq!(Geometry::decode(&binary).expect("binary decodes"), g);
        assert_eq!(Geometry::decode(&ascii).expect("ascii decodes"), g);
        assert_eq!(binary[5] & 0b11_0000, 0b11_0000);
    }

    #[test]
    fn corner_normals_and_uv_sets_validate_counts_and_names() {
        let mut bad_normals = geometry(None);
        bad_normals.corner_normals = Some(vec![[0.0, 1.0, 0.0]]);
        assert!(matches!(
            bad_normals.encode_binary().unwrap_err(),
            EncodeError::CornerNormalCount { expected: 3, found: 1 }
        ));
        assert!(matches!(
            bad_normals.encode_ascii().unwrap_err(),
            EncodeError::CornerNormalCount { expected: 3, found: 1 }
        ));

        let mut dup_uvs = geometry(None);
        dup_uvs.uv_sets = Some(vec![
            UvSet {
                name: "map2".to_string(),
                uvs: vec![[0.0, 0.0]; 3],
            },
            UvSet {
                name: "map2".to_string(),
                uvs: vec![[1.0, 1.0]; 3],
            },
        ]);
        assert!(matches!(
            dup_uvs.encode_binary().unwrap_err(),
            EncodeError::UvSetName { .. }
        ));

        let mut bad_uv_count = geometry(None);
        bad_uv_count.uv_sets = Some(vec![UvSet {
            name: "lightmap".to_string(),
            uvs: vec![[0.0, 0.0]; 2],
        }]);
        assert!(matches!(
            bad_uv_count.encode_binary().unwrap_err(),
            EncodeError::UvSetCount {
                expected: 3,
                found: 2,
                ..
            }
        ));
    }

    #[test]
    fn strings_over_255_bytes_are_refused_and_empty_mesh_uv_sets_round_trip() {
        let mut long_uv = geometry(None);
        long_uv.uv_sets = Some(vec![UvSet {
            name: "a".repeat(260),
            uvs: vec![[0.0, 0.0]; 3],
        }]);
        assert!(matches!(
            long_uv.encode_binary().unwrap_err(),
            EncodeError::StringTooLong { what: "uv set name", len: 260 }
        ));
        assert!(matches!(
            long_uv.encode_ascii().unwrap_err(),
            EncodeError::StringTooLong { what: "uv set name", len: 260 }
        ));

        let mut empty_uv = Geometry::new(Vec::new(), Vec::new());
        empty_uv.uv_sets = Some(vec![UvSet {
            name: "uv".to_string(),
            uvs: Vec::new(),
        }]);
        let encoded = empty_uv.encode_binary().expect("empty mesh uv set encodes");
        assert_eq!(Geometry::decode(&encoded).expect("decodes"), empty_uv);
    }
}
