//! `.krscam` — cameras: the camera layer that sits beside a layout.
//!
//! One container holds a *rig* of cameras, mirroring `.krsx`'s light rig. Each camera
//! carries the parameters a shot needs plus a canonical placement, using the same
//! conventions as `.krsly` (row-major, translation in the fourth column, Y-up metres), so
//! a layout can place a camera without any further conversion.

use serde::{Deserialize, Serialize};

use kur1ous_index::{encode_member};

/// Member version for `.krscam`.
pub const VERSION: u16 = 1;

/// The camera layer: named cameras, each with its shot parameters and placement.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct CameraRig {
    pub name: String,
    pub cameras: Vec<Camera>,
}

/// One camera.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Camera {
    pub name: String,
    /// `"perspective"`, `"orthographic"`, `"vr"`, … — free-form, so a DCC can carry its
    /// own kind through the format without a schema change.
    pub kind: String,
    /// Focal length in millimetres (perspective cameras).
    pub focal_length: f32,
    /// Film back / sensor width in millimetres.
    pub sensor_width: f32,
    /// Clipping range in canonical metres.
    pub near_clip: f32,
    pub far_clip: f32,
    /// Canonical placement: row-major 4x4, translation in the fourth column.
    pub transform: [f32; 16],
}

/// A 50 mm camera on a 36 mm back, clipping 0.1 m to 1 km, at the origin.
pub fn identity() -> [f32; 16] {
    [
        1.0, 0.0, 0.0, 0.0, //
        0.0, 1.0, 0.0, 0.0, //
        0.0, 0.0, 1.0, 0.0, //
        0.0, 0.0, 0.0, 1.0,
    ]
}

impl Camera {
    /// A perspective camera with the usual defaults for the given name.
    pub fn new(name: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            kind: "perspective".into(),
            focal_length: 50.0,
            sensor_width: 36.0,
            near_clip: 0.1,
            far_clip: 1000.0,
            transform: identity(),
        }
    }

    /// Check the invariants every consumer relies on.
    ///
    /// Encoding refuses bad numbers rather than writing a camera that cannot be used: the
    /// same discipline the geometry codec follows, and for the same reason — a value that
    /// cannot be represented is worse than an error, because it fails later and elsewhere.
    pub fn validate(&self) -> Result<(), EncodeError> {
        for (label, value) in [
            ("focal_length", self.focal_length),
            ("sensor_width", self.sensor_width),
            ("near_clip", self.near_clip),
            ("far_clip", self.far_clip),
        ] {
            if !value.is_finite() {
                return Err(EncodeError::NonFinite(label));
            }
            if value <= 0.0 {
                return Err(EncodeError::NotPositive(label, value));
            }
        }
        for value in self.transform {
            if !value.is_finite() {
                return Err(EncodeError::NonFinite("transform"));
            }
        }
        Ok(())
    }
}

// `decode`, `address` and the `Member` impl come from the macro. `encode` stays here, because this
// is the one member that validates before writing — and it now has `address` too, which it was
// missing while the members written after it had one.
kur1ous_index::member_impl!(CameraRig, kur1ous_index::RecordKind::Camera, VERSION, no_encode);

impl CameraRig {
    pub fn new(name: impl Into<String>, cameras: Vec<Camera>) -> Self {
        Self {
            name: name.into(),
            cameras,
        }
    }

    /// Build a complete `.krscam` container.
    ///
    /// The cameras are validated first, so a rig that cannot be used is refused
    /// before any bytes are written.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        for camera in &self.cameras {
            camera.validate()?;
        }
        encode_member(self).map_err(EncodeError::from)
    }
}

/// Kept as the crate's own name for the shared member error.
pub use kur1ous_index::MemberError as DecodeError;

/// Why a rig could not be written.
///
/// `Json` wraps the shared member error: serialisation is the one failure this
/// crate shares with every other member, while the camera invariants below are
/// its own.
#[derive(Debug)]
pub enum EncodeError {
    NonFinite(&'static str),
    NotPositive(&'static str, f32),
    Json(kur1ous_index::MemberError),
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::NonFinite(what) => write!(f, "camera {what} is not finite"),
            Self::NotPositive(what, value) => {
                write!(f, "camera {what} must be positive, got {value}")
            }
            Self::Json(e) => e.fmt(f),
        }
    }
}

impl std::error::Error for EncodeError {}

impl From<kur1ous_index::MemberError> for EncodeError {
    fn from(e: kur1ous_index::MemberError) -> Self {
        Self::Json(e)
    }
}

#[cfg(test)]
mod tests {
    use kur1ous_index::{decode_member, Member, RecordKind};
    use super::*;

    fn sample() -> CameraRig {
        let mut hero = Camera::new("hero_shot");
        hero.focal_length = 35.0;
        hero.transform[3] = 2.0;
        hero.transform[11] = -3.0;
        CameraRig::new(
            "hero_cams",
            vec![hero, Camera::new("insert_shot")],
        )
    }

    #[test]
    fn round_trips() {
        let rig = sample();
        let bytes = rig.encode().expect("encode");
        assert_eq!(CameraRig::decode(&bytes).expect("decode"), rig);
    }

    #[test]
    fn decodes_only_its_own_kind() {
        let bytes = sample().encode().expect("encode");
        assert!(CameraRig::decode(&bytes).is_ok());
        // A container of another kind must not be mistaken for cameras.
        let lightish = kur1ous_index::build_container(RecordKind::Light.as_byte(), 1, b"{}", [0u8; 32]);
        assert!(matches!(
            CameraRig::decode(&lightish),
            Err(DecodeError::BadContainer(RecordKind::Camera))
        ));
    }

    #[test]
    fn rejects_bad_shot_parameters() {
        for (mutate, expected) in [
            (
                (|c: &mut Camera| c.focal_length = f32::NAN) as fn(&mut Camera),
                "focal_length",
            ),
            (|c: &mut Camera| c.sensor_width = 0.0, "sensor_width"),
            (|c: &mut Camera| c.near_clip = -1.0, "near_clip"),
            (|c: &mut Camera| c.far_clip = f32::INFINITY, "far_clip"),
        ] {
            let mut camera = Camera::new("shot");
            mutate(&mut camera);
            let rig = CameraRig::new("rig", vec![camera]);
            match rig.encode() {
                Err(EncodeError::NonFinite(what)) | Err(EncodeError::NotPositive(what, _)) => {
                    assert_eq!(what, expected)
                }
                other => panic!("expected a validation error for {expected}, got {other:?}"),
            }
        }
    }

    #[test]
    fn identity_is_identity() {
        let camera = Camera::new("shot");
        assert_eq!(camera.transform, identity());
        assert_eq!(camera.kind, "perspective");
    }
}
