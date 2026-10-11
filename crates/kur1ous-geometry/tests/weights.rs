//! Skin weights in `.krsgeo`: the third append-only section.
//!
//! Run: `cargo test -p kur1ous-geometry`.

use kur1ous_geometry::{Geometry, Weights, BINARY_MAGIC, BINARY_VERSION};

fn quad() -> Geometry {
    let mut geometry = Geometry::new(
        vec![
            [0.0, 0.0, 0.0],
            [1.0, 0.0, 0.0],
            [1.0, 0.0, 1.0],
            [0.0, 0.0, 1.0],
        ],
        vec![vec![0, 1, 2, 3]],
    );
    geometry.weights = Some(Weights::new(
        vec!["hip".to_string(), "spine".to_string()],
        // Four influences x four vertices, in vertex order.
        vec![0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0],
        vec![
            0.75, 0.25, 0.0, 0.0, 0.75, 0.25, 0.0, 0.0, 0.75, 0.25, 0.0, 0.0, 0.75, 0.25, 0.0,
            0.0,
        ],
    ));
    geometry
}

#[test]
fn weights_round_trip_in_both_encodings() {
    let geometry = quad();
    for encoding in ["ascii", "binary"] {
        let decoded = Geometry::decode(&geometry.encode(encoding).expect("encodes")).expect("decodes");
        assert_eq!(decoded, geometry, "{encoding}");
        let weights = decoded.weights.expect("weights survive");
        assert_eq!(weights.influences, 4);
        assert_eq!(weights.joints.len(), 2);
        assert_eq!(weights.index(0, 0), Some(0));
        assert_eq!(weights.index(0, 1), Some(1));
        assert_eq!(weights.index(0, 4), None, "past the influence count");
    }
}

#[test]
fn weights_are_the_third_section_behind_flag_bit_two() {
    let bytes = quad().encode_binary().expect("encodes");
    assert_eq!(&bytes[..4], &BINARY_MAGIC);
    assert_eq!(bytes[4], BINARY_VERSION);
    assert_eq!(bytes[5] & 0b100, 0b100, "the weights flag is set");
}

#[test]
fn a_reader_that_predates_weights_ignores_the_trailing_section() {
    // The view an older reader takes: bit 2 cleared. The section is last, so its bytes are
    // simply never reached - which is what "append-only" buys.
    let mut bytes = quad().encode_binary().expect("encodes");
    bytes[5] &= !0b100;
    let older = Geometry::decode(&bytes).expect("an older reader still reads it");
    assert_eq!(older.verts.len(), 4);
    assert_eq!(older.polys, vec![vec![0, 1, 2, 3]]);
    assert_eq!(older.weights, None, "it does not know what the trailing bytes are");
}

#[test]
fn an_index_that_names_no_joint_is_refused() {
    let mut geometry = quad();
    geometry.weights = Some(Weights::new(
        vec!["hip".to_string()],
        vec![0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0],
        vec![1.0; 16],
    ));
    let error = geometry.encode("binary").expect_err("joint 1 does not exist");
    assert!(error.to_string().contains("lists 1 joints"), "{error}");
}

#[test]
fn a_count_that_does_not_match_the_vertices_is_refused() {
    let mut geometry = quad();
    geometry.weights = Some(Weights::new(vec!["hip".to_string()], vec![0; 4], vec![1.0; 4]));
    let error = geometry
        .encode("ascii")
        .expect_err("4 entries for 4 vertices x 4 influences");
    assert!(error.to_string().contains("expected one entry per vertex"), "{error}");
}

#[test]
fn a_non_finite_weight_is_refused() {
    let mut geometry = quad();
    let mut weights = Weights::new(vec!["hip".to_string()], vec![0; 16], vec![1.0; 16]);
    weights.weights[3] = f32::NAN;
    geometry.weights = Some(weights);
    assert!(geometry.encode("binary").is_err());
}

#[test]
fn an_all_zero_set_normalises_away() {
    let mut geometry = quad();
    geometry.weights = Some(Weights::new(vec!["hip".to_string()], vec![0; 16], vec![0.0; 16]));
    assert_eq!(geometry.normalized().weights, None, "nothing is driven");
}

#[test]
fn both_encodings_carry_the_same_weights() {
    let geometry = quad();
    let ascii = Geometry::decode(&geometry.encode("ascii").unwrap()).unwrap();
    let binary = Geometry::decode(&geometry.encode("binary").unwrap()).unwrap();
    assert_eq!(ascii.weights, binary.weights);
    assert_eq!(ascii.normalized(), binary.normalized());
}
