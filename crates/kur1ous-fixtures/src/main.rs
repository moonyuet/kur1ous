//! Regenerate the committed test fixtures in `tests/fixtures/`.

use std::path::PathBuf;

fn main() -> std::io::Result<()> {
    let fixtures = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("tests")
        .join("fixtures");

    kur1ous_fixtures::write_fixtures(&fixtures)?;
    println!("wrote fixtures to {}", fixtures.display());
    Ok(())
}
