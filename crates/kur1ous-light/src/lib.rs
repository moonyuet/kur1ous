//! `.krsx` — lighting rig / HDRI / render context.
//!
//! One container holds a named lighting rig plus its optional HDRI environment reference
//! and canonical lights, mirroring `.krscam`'s camera rig.

use serde::{Deserialize, Serialize};

use kur1ous_index::{encode_member, RecordKind};

/// Member version for `.krsx`.
pub const VERSION: u16 = 1;

/// Canonical 4x4 identity matrix: row-major, translation in the fourth column, Y-up metres.
pub fn identity() -> [f32; 16] {
    [
        1.0, 0.0, 0.0, 0.0, //
        0.0, 1.0, 0.0, 0.0, //
        0.0, 0.0, 1.0, 0.0, //
        0.0, 0.0, 0.0, 1.0,
    ]
}

fn default_intensity() -> f32 {
    1.0
}

fn default_color() -> [f32; 3] {
    [1.0, 1.0, 1.0]
}

/// A canonical light source description.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Light {
    pub name: String,
    /// Canonical light type: `"area"`, `"directional"`, `"point"`, `"spot"`, `"dome"`, ...
    pub kind: String,
    /// Linear multiplier (non-negative).
    #[serde(default = "default_intensity")]
    pub intensity: f32,
    /// Exposure stop offset (`2^exposure` scale).
    #[serde(default)]
    pub exposure: f32,
    /// Linear RGB tint, non-negative.
    #[serde(default = "default_color")]
    pub color: [f32; 3],
    /// Optional correlated colour temperature in Kelvin.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub color_temperature: Option<f32>,
    /// Optional colour-map reference: a texture content address or path, like the texture
    /// references in `.krsmt`. A host wires it to drive the light's colour.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub color_map: Option<String>,
    /// Physical emitter width in canonical metres (area lights).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub width: Option<f32>,
    /// Physical emitter height in canonical metres (area lights).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub height: Option<f32>,
    /// Outer cone angle in degrees for spotlights, in `(0, 180]`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cone_angle: Option<f32>,
    /// Soft falloff / penumbra angle in degrees for spotlights.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub penumbra_angle: Option<f32>,
    /// Beam spread angle in degrees for area lights, in `(0, 180]`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub spread: Option<f32>,
    /// Canonical placement: row-major 4x4, translation in the fourth column.
    #[serde(default = "identity")]
    pub transform: [f32; 16],
}

impl Light {
    /// A light of `kind` with neutral white colour, unit intensity, and identity transform.
    pub fn new(name: impl Into<String>, kind: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            kind: kind.into(),
            intensity: default_intensity(),
            exposure: 0.0,
            color: default_color(),
            color_temperature: None,
            color_map: None,
            width: None,
            height: None,
            cone_angle: None,
            penumbra_angle: None,
            spread: None,
            transform: identity(),
        }
    }

    /// Validate all numeric parameters before writing.
    pub fn validate(&self) -> Result<(), EncodeError> {
        if !self.intensity.is_finite() {
            return Err(EncodeError::NonFinite("intensity"));
        }
        if self.intensity < 0.0 {
            return Err(EncodeError::Negative("intensity", self.intensity));
        }
        if !self.exposure.is_finite() {
            return Err(EncodeError::NonFinite("exposure"));
        }
        for c in self.color {
            if !c.is_finite() {
                return Err(EncodeError::NonFinite("color"));
            }
            if c < 0.0 {
                return Err(EncodeError::Negative("color", c));
            }
        }
        if let Some(color_map) = &self.color_map {
            if color_map.trim().is_empty() {
                return Err(EncodeError::EmptyColorMap);
            }
        }
        for (label, opt) in [
            ("color_temperature", self.color_temperature),
            ("width", self.width),
            ("height", self.height),
        ] {
            if let Some(value) = opt {
                if !value.is_finite() {
                    return Err(EncodeError::NonFinite(label));
                }
                if value <= 0.0 {
                    return Err(EncodeError::NotPositive(label, value));
                }
            }
        }
        for (label, opt) in [("cone_angle", self.cone_angle), ("spread", self.spread)] {
            if let Some(angle) = opt {
                if !angle.is_finite() {
                    return Err(EncodeError::NonFinite(label));
                }
                if angle <= 0.0 || angle > 180.0 {
                    return Err(EncodeError::OutOfRange(label, angle));
                }
            }
        }
        if let Some(penumbra) = self.penumbra_angle {
            if !penumbra.is_finite() {
                return Err(EncodeError::NonFinite("penumbra_angle"));
            }
            if penumbra < 0.0 {
                return Err(EncodeError::Negative("penumbra_angle", penumbra));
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

/// A canonical lighting rig.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
pub struct LightRig {
    pub name: String,
    /// Content address of the environment / HDRI, if any.
    pub hdri: Option<[u8; 32]>,
    pub lights: Vec<Light>,
}

kur1ous_index::member_impl!(LightRig, RecordKind::Light, VERSION, no_encode);

impl LightRig {
    pub fn new(name: impl Into<String>, lights: Vec<Light>) -> Self {
        Self {
            name: name.into(),
            hdri: None,
            lights,
        }
    }

    /// Build a complete `.krsx` container after validating all lights.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        for light in &self.lights {
            light.validate()?;
        }
        encode_member(self).map_err(EncodeError::from)
    }
}

/// Kept as the crate's own name for the shared member error.
pub use kur1ous_index::MemberError as DecodeError;

/// Why a light rig could not be written.
#[derive(Debug)]
pub enum EncodeError {
    NonFinite(&'static str),
    Negative(&'static str, f32),
    NotPositive(&'static str, f32),
    OutOfRange(&'static str, f32),
    EmptyColorMap,
    Json(kur1ous_index::MemberError),
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::NonFinite(what) => write!(f, "light {what} is not finite"),
            Self::Negative(what, value) => {
                write!(f, "light {what} must be non-negative, got {value}")
            }
            Self::NotPositive(what, value) => {
                write!(f, "light {what} must be positive, got {value}")
            }
            Self::OutOfRange(what, value) => {
                write!(f, "light {what} must be in (0, 180], got {value}")
            }
            Self::EmptyColorMap => write!(f, "light color_map is empty"),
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
    use super::*;

    #[test]
    fn round_trips() {
        let mut key = Light::new("key", "area");
        key.intensity = 2.5;
        key.exposure = 1.0;
        key.width = Some(1.2);
        key.height = Some(0.8);
        key.transform[3] = 2.0;

        let rig = LightRig {
            name: "studio_soft".into(),
            hdri: Some([7u8; 32]),
            lights: vec![key, Light::new("rim", "directional")],
        };
        let bytes = rig.encode().expect("encode");
        assert_eq!(LightRig::decode(&bytes).expect("decode"), rig);
    }

    #[test]
    fn v0_provisional_payload_decodes_with_defaults() {
        #[derive(Serialize, Deserialize)]
        struct V0Member {
            name: String,
            hdri: Option<[u8; 32]>,
            lights: Vec<V0OwnedLight>,
        }
        #[derive(Serialize, Deserialize)]
        struct V0OwnedLight {
            name: String,
            kind: String,
        }
        impl kur1ous_index::Member for V0Member {
            const KIND: RecordKind = RecordKind::Light;
            const VERSION: u16 = 0;
        }
        let v0 = V0Member {
            name: "studio".into(),
            hdri: None,
            lights: vec![V0OwnedLight {
                name: "key".into(),
                kind: "area".into(),
            }],
        };
        let encoded = encode_member(&v0).expect("encode v0");
        let rig = LightRig::decode(&encoded).expect("decode v0");
        assert_eq!(rig.lights.len(), 1);
        assert_eq!(rig.lights[0], Light::new("key", "area"));
    }

    #[test]
    fn rejects_wrong_kind() {
        let bytes = kur1ous_index::build_container(
            RecordKind::Camera.as_byte(),
            1,
            b"{}",
            [0u8; 32],
        );
        assert!(matches!(
            LightRig::decode(&bytes),
            Err(DecodeError::BadContainer(RecordKind::Light))
        ));
    }

    #[test]
    fn rejects_invalid_light_parameters() {
        let cases: [(&str, fn(&mut Light)); 6] = [
            ("intensity", |l| l.intensity = -1.0),
            ("exposure", |l| l.exposure = f32::NAN),
            ("color", |l| l.color = [1.0, -0.1, 1.0]),
            ("width", |l| l.width = Some(0.0)),
            ("cone_angle", |l| l.cone_angle = Some(200.0)),
            ("penumbra_angle", |l| l.penumbra_angle = Some(-5.0)),
        ];
        for (expected, mutate) in cases {
            let mut light = Light::new("bad", "spot");
            mutate(&mut light);
            let rig = LightRig::new("rig", vec![light]);
            match rig.encode() {
                Err(
                    EncodeError::NonFinite(what)
                    | EncodeError::Negative(what, _)
                    | EncodeError::NotPositive(what, _)
                    | EncodeError::OutOfRange(what, _),
                ) => assert_eq!(what, expected),
                other => panic!("expected validation error for {expected}, got {other:?}"),
            }
        }
    }


    #[test]
    fn a_color_map_and_temperature_round_trip() {
        let mut light = Light::new("warm", "area");
        light.color_map = Some("textures/warm.png".into());
        light.color_temperature = Some(4000.0);
        let rig = LightRig::new("rig", vec![light.clone()]);
        let decoded = LightRig::decode(&rig.encode().expect("encodes")).expect("decodes");
        assert_eq!(decoded.lights[0], light);
        assert_eq!(decoded.lights[0].color_map.as_deref(), Some("textures/warm.png"));
        assert_eq!(decoded.lights[0].color_temperature, Some(4000.0));
    }

    #[test]
    fn an_empty_color_map_is_refused() {
        let mut light = Light::new("mapped", "point");
        light.color_map = Some("   ".into());
        assert!(matches!(
            LightRig::new("rig", vec![light]).encode().unwrap_err(),
            EncodeError::EmptyColorMap
        ));
    }
}
