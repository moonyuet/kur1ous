//! Animation members: a clip of keyed channels.
//!
//! A clip is a list of tracks, and a track is a channel of one target: a **string**, not a joint
//! name. That is the one design decision here, and it is what lets a single member carry skeleton
//! animation (`target: "hip", channel: "tx"`) and shape-key animation
//! (`target: "jaw_open", channel: "weight"`) without a second format that differs only in what
//! the target names.
//!
//! Time is in **seconds**, canonical, and values are scalars: a translation is three channels, a
//! rotation is whatever the rig's convention makes it. Keeping channels scalar means the format
//! does not have to take a position on quaternion order or Euler convention, which is exactly the
//! kind of decision a shared format should refuse to make.
//!
//! `bezier` is carried as an interpolation name but sampled linearly, because a bezier curve
//! needs tangents this version does not store. Saying so beats storing a name that a reader
//! silently treats as something else.

use serde::{Deserialize, Serialize};

use kur1ous_index::{encode_member, RecordKind};

pub use kur1ous_index::MemberError as DecodeError;

/// The version new `.krsa` containers claim.
pub const VERSION: u16 = 1;

/// How a key's value is approached from the one before it.
pub const INTERPOLATIONS: [&str; 3] = ["linear", "held", "bezier"];

/// One keyed value at a time.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Key {
    /// Seconds from the start of the clip.
    pub time: f32,
    pub value: f32,
    /// `"linear"`, `"held"` or `"bezier"`; see the module note about the last one.
    #[serde(default = "default_interpolation")]
    pub interpolation: String,
}

fn default_interpolation() -> String {
    "linear".to_string()
}

impl Key {
    pub fn new(time: f32, value: f32) -> Self {
        Self { time, value, interpolation: default_interpolation() }
    }

    /// A key that holds its value until the next one.
    pub fn constant(mut self) -> Self {
        self.interpolation = "held".into();
        self
    }

    pub fn bezier(mut self) -> Self {
        self.interpolation = "bezier".into();
        self
    }
}

/// One channel of one target.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Track {
    /// What is animated: a joint name, a shape key name, anything a host can resolve.
    pub target: String,
    /// Which channel of it, in the host's own vocabulary (`"tx"`, `"ry"`, `"weight"`, …).
    pub channel: String,
    pub keys: Vec<Key>,
}

impl Track {
    pub fn new(target: impl Into<String>, channel: impl Into<String>, keys: Vec<Key>) -> Self {
        Self { target: target.into(), channel: channel.into(), keys }
    }

    /// The last key's time — zero for a track with no keys.
    pub fn end(&self) -> f32 {
        self.keys.last().map(|key| key.time).unwrap_or(0.0)
    }

    /// The value at `time`.
    ///
    /// Before the first key it holds the first value and after the last it holds the last, which
    /// is what every host does with a clip that does not span the frame range. A `held` key
    /// holds until the next one; a `bezier` key is sampled linearly, since the tangents it would
    /// need are not stored. A non-finite time, or a track carrying a non-finite key, samples
    /// nothing rather than producing NaN or silently reading the last value.
    pub fn sample(&self, time: f32) -> Option<f32> {
        if !time.is_finite() {
            return None;
        }
        let first = self.keys.first()?;
        if !first.time.is_finite() || !first.value.is_finite() {
            return None;
        }
        if time <= first.time {
            return Some(first.value);
        }
        let mut previous = first;
        for key in self.keys.iter().skip(1) {
            if !key.time.is_finite() || !key.value.is_finite() {
                return None;
            }
            if time < key.time {
                if previous.interpolation == "held" {
                    return Some(previous.value);
                }
                let span = key.time - previous.time;
                if span <= 0.0 {
                    return Some(key.value);
                }
                let ratio = (time - previous.time) / span;
                return Some(previous.value + (key.value - previous.value) * ratio);
            }
            previous = key;
        }
        Some(previous.value)
    }
}

/// A clip: named tracks over a span of seconds.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Clip {
    pub name: String,
    pub tracks: Vec<Track>,
    /// Frames per second this clip was recorded at, when it came from a timeline.
    ///
    /// Canonical time is seconds, so this is metadata for round-tripping rather than the unit the
    /// keys are stored in: USD calls the same idea `timeCodesPerSecond`, FBX calls it `TimeMode`.
    /// `None` means the clip did not come from a frame-based source.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub fps: Option<f32>,
    /// The span the clip was recorded over, in canonical seconds.
    ///
    /// An **explicit** range rather than a scene playback range, which is what lets two hosts
    /// record the same clip from one rig. USD carries the same pair as `StartTimeCode` and
    /// `EndTimeCode`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub start: Option<f32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub end: Option<f32>,
}

impl Clip {
    pub fn new(name: impl Into<String>, tracks: Vec<Track>) -> Self {
        Self {
            name: name.into(),
            tracks,
            fps: None,
            start: None,
            end: None,
        }
    }

    /// The clip's span: the last key in any track.
    pub fn duration(&self) -> f32 {
        self.tracks.iter().map(Track::end).fold(0.0, f32::max)
    }

    /// Every target the clip animates, in first-seen order.
    pub fn targets(&self) -> Vec<String> {
        let mut seen: Vec<String> = Vec::new();
        for track in &self.tracks {
            if !seen.contains(&track.target) {
                seen.push(track.target.clone());
            }
        }
        seen
    }

    /// The track for `target`/`channel`, if the clip has one.
    pub fn track(&self, target: &str, channel: &str) -> Option<&Track> {
        self.tracks
            .iter()
            .find(|track| track.target == target && track.channel == channel)
    }

    /// Every target's value at `time`, keyed by target and channel.
    pub fn pose(&self, time: f32) -> std::collections::BTreeMap<(String, String), f32> {
        let mut pose = std::collections::BTreeMap::new();
        for track in &self.tracks {
            if let Some(value) = track.sample(time) {
                pose.insert((track.target.clone(), track.channel.clone()), value);
            }
        }
        pose
    }

    /// Build a complete `.krsa` container, refusing non-finite metadata or keys and unsorted key
    /// times before anything is written.
    pub fn encode(&self) -> Result<Vec<u8>, EncodeError> {
        if let Some(fps) = self.fps {
            if !fps.is_finite() || fps <= 0.0 {
                return Err(EncodeError::InvalidFps);
            }
        }
        for (field, value) in [("start", self.start), ("end", self.end)] {
            if let Some(value) = value {
                if !value.is_finite() {
                    return Err(EncodeError::NonFinite {
                        field: field.to_string(),
                    });
                }
            }
        }
        for track in &self.tracks {
            for (index, key) in track.keys.iter().enumerate() {
                if !key.time.is_finite() {
                    return Err(EncodeError::NonFinite {
                        field: format!("track '{}'.{} key {} time", track.target, track.channel, index),
                    });
                }
                if !key.value.is_finite() {
                    return Err(EncodeError::NonFinite {
                        field: format!("track '{}'.{} key {} value", track.target, track.channel, index),
                    });
                }
                if index > 0 && key.time <= track.keys[index - 1].time {
                    return Err(EncodeError::UnsortedKeys {
                        target: track.target.clone(),
                        channel: track.channel.clone(),
                        index,
                    });
                }
            }
        }
        encode_member(self).map_err(EncodeError::Member)
    }
}

/// Why a clip cannot be written.
#[derive(Debug)]
pub enum EncodeError {
    /// The shared container error.
    Member(DecodeError),
    /// `fps` is present but not a positive finite number.
    InvalidFps,
    /// A metadata field, key time or key value is NaN or infinite.
    NonFinite { field: String },
    /// A key's time does not strictly increase after the previous key.
    UnsortedKeys {
        target: String,
        channel: String,
        index: usize,
    },
}

impl std::fmt::Display for EncodeError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Member(error) => write!(f, "{error}"),
            Self::InvalidFps => write!(f, "animation fps must be a positive finite number"),
            Self::NonFinite { field } => write!(f, "animation {field} is not finite"),
            Self::UnsortedKeys { target, channel, index } => write!(
                f,
                "animation track {target:?}.{channel} key {index} is not sorted after the previous key"
            ),
        }
    }
}

impl std::error::Error for EncodeError {}

impl From<DecodeError> for EncodeError {
    fn from(error: DecodeError) -> Self {
        Self::Member(error)
    }
}

// `decode`, `address` and the `Member` impl from the shared macro; `encode` stays here so the
// clip validates metadata, key finiteness and sorted key times before writing.
impl Default for Clip {
    /// Everything empty, so a literal can say `..Default::default()` and keep compiling as the
    /// format grows. `Clip` had no constructor: every test built it field by field.
    fn default() -> Self {
        Self {
            name: String::new(),
            tracks: Vec::new(),
            fps: None,
            start: None,
            end: None,
        }
    }
}

kur1ous_index::member_impl!(Clip, RecordKind::Animation, VERSION, no_encode);

#[cfg(test)]
mod tests {
    use kur1ous_index::MemberError;
    use super::*;

    fn walk() -> Clip {
        Clip::new(
            "hero_walk",
            vec![
                Track::new(
                    "hip",
                    "tx",
                    vec![Key::new(0.0, 0.0), Key::new(1.0, 0.4), Key::new(2.0, 0.0)],
                ),
                Track::new("hip", "ty", vec![Key::new(0.0, 0.95).constant()]),
                Track::new("jaw_open", "weight", vec![Key::new(0.0, 0.0), Key::new(1.0, 1.0)]),
            ],
        )
    }

    #[test]
    fn sampling_non_finite_time_returns_nothing() {
        let hip = Track::new(
            "hip",
            "tx",
            vec![Key::new(0.0, 0.0), Key::new(1.0, 1.0)],
        );
        assert_eq!(hip.sample(f32::NAN), None);
        assert_eq!(hip.sample(f32::INFINITY), None);
        assert!(walk().pose(f32::NAN).is_empty());
    }

    #[test]
    fn unsorted_or_duplicate_key_times_are_refused() {
        for keys in [
            vec![Key::new(1.0, 0.0), Key::new(0.0, 1.0)],
            vec![Key::new(0.5, 0.0), Key::new(0.5, 1.0)],
        ] {
            let clip = Clip::new("bad", vec![Track::new("hip", "tx", keys)]);
            let error = clip.encode().expect_err("key times must strictly increase");
            assert!(matches!(error, EncodeError::UnsortedKeys { index: 1, .. }), "{error}");
        }
    }

    #[test]
    fn non_finite_keys_and_metadata_are_refused() {
        let bad_key = Clip::new(
            "bad",
            vec![Track::new("hip", "tx", vec![Key::new(0.0, f32::NAN)])],
        );
        assert!(matches!(
            bad_key.encode(),
            Err(EncodeError::NonFinite { .. })
        ));
        let bad_time = Clip::new(
            "bad",
            vec![Track::new("hip", "tx", vec![Key::new(f32::INFINITY, 0.0)])],
        );
        assert!(matches!(
            bad_time.encode(),
            Err(EncodeError::NonFinite { .. })
        ));
        let mut bad_fps = walk();
        bad_fps.fps = Some(f32::NAN);
        assert!(matches!(bad_fps.encode(), Err(EncodeError::InvalidFps)));
        let mut bad_range = walk();
        bad_range.start = Some(f32::INFINITY);
        assert!(matches!(
            bad_range.encode(),
            Err(EncodeError::NonFinite { .. })
        ));
    }

    #[test]
    fn a_clip_round_trips() {
        let clip = walk();
        assert_eq!(Clip::decode(&clip.encode().expect("encodes")).expect("decodes"), clip);
    }

    #[test]
    fn a_clip_carries_joints_and_shape_keys_in_one_format() {
        let clip = walk();
        assert_eq!(clip.targets(), vec!["hip".to_string(), "jaw_open".to_string()]);
        assert_eq!(clip.duration(), 2.0);
        assert_eq!(clip.track("hip", "tx").map(Track::end), Some(2.0));
        assert!(clip.track("hip", "tz").is_none());
    }

    #[test]
    fn sampling_interpolates_holds_and_clamps() {
        let clip = walk();
        let hip = clip.track("hip", "tx").expect("hip tx");
        assert_eq!(hip.sample(-1.0), Some(0.0), "before the first key it holds");
        assert_eq!(hip.sample(0.0), Some(0.0));
        assert_eq!(hip.sample(0.5), Some(0.2), "halfway is halfway");
        assert_eq!(hip.sample(1.0), Some(0.4));
        assert_eq!(hip.sample(1.5), Some(0.2));
        assert_eq!(hip.sample(9.0), Some(0.0), "after the last key it holds");

        let held = clip.track("hip", "ty").expect("hip ty");
        assert_eq!(held.sample(100.0), Some(0.95));
    }

    #[test]
    fn a_constant_key_does_not_drift_towards_the_next_one() {
        let track = Track::new(
            "flag",
            "w",
            vec![Key::new(0.0, 1.0).constant(), Key::new(1.0, 0.0)],
        );
        assert_eq!(track.sample(0.99), Some(1.0));
        assert_eq!(track.sample(1.0), Some(0.0));
    }

    #[test]
    fn a_pose_is_every_target_at_a_time() {
        let pose = walk().pose(1.0);
        assert_eq!(pose.get(&("hip".to_string(), "tx".to_string())), Some(&0.4));
        assert_eq!(pose.get(&("jaw_open".to_string(), "weight".to_string())), Some(&1.0));
    }

    #[test]
    fn the_address_is_the_payload_hash() {
        let clip = walk();
        assert_eq!(clip.address().unwrap(), walk().address().unwrap());
        let mut other = walk();
        other.tracks[0].keys[1].value = 0.5;
        assert_ne!(clip.address().unwrap(), other.address().unwrap());
    }

    #[test]
    fn a_rig_is_not_a_clip() {
        let bytes = walk().encode().unwrap();
        let error = Clip::decode(&bytes[..4]).expect_err("a stub is not a container");
        assert!(error.to_string().contains("krsa"), "{error}");
        // And the version this crate writes is the one a reader should expect.
        assert_eq!(VERSION, 1);
        assert_eq!(INTERPOLATIONS.len(), 3);
        let _: fn() -> MemberError = || MemberError::BadContainer(RecordKind::Animation);
    }
}
