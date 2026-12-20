//! Line-based diff engine used by `.krs` debug/diff tooling.

use std::fmt;

/// A single edit step between two texts.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Edit {
    /// Line present in both, unchanged.
    Equal(String),
    /// Line only present in `a` (removed).
    Delete(String),
    /// Line only present in `b` (added).
    Insert(String),
}

/// The largest LCS table (rows × columns) one diff may allocate.
///
/// The table is `usize` per cell, so this caps it at about 32 MiB. Inputs beyond the limit still
/// diff safely — [`try_diff_lines`] refuses and [`diff_lines`] falls back to a whole-document
/// replacement — instead of exhausting memory.
pub const MAX_TABLE_CELLS: usize = 4_000_000;

/// Why a diff could not use the LCS table.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum DiffError {
    /// The two line counts would make the LCS table larger than [`MAX_TABLE_CELLS`].
    TooLarge {
        lines_a: usize,
        lines_b: usize,
        cells: u128,
        limit: usize,
    },
}

impl fmt::Display for DiffError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            DiffError::TooLarge {
                lines_a,
                lines_b,
                cells,
                limit,
            } => write!(
                f,
                "diff table too large: {lines_a} × {lines_b} lines = {cells} cells (limit {limit}); use a byte-level or line-chunk diff"
            ),
        }
    }
}

impl std::error::Error for DiffError {}

/// Compute a line diff using a longest-common-subsequence table.
///
/// This never recurses and never allocates a table larger than [`MAX_TABLE_CELLS`]. An input pair
/// over the limit returns a conservative delete-all/insert-all script; call [`try_diff_lines`]
/// when the caller needs to know.
pub fn diff_lines(a: &str, b: &str) -> Vec<Edit> {
    match try_diff_lines(a, b) {
        Ok(edits) => edits,
        Err(DiffError::TooLarge { .. }) => {
            let mut edits: Vec<Edit> = a.lines().map(|line| Edit::Delete(line.to_string())).collect();
            edits.extend(b.lines().map(|line| Edit::Insert(line.to_string())));
            edits
        }
    }
}

/// Compute a line diff, refusing inputs whose LCS table would exceed [`MAX_TABLE_CELLS`].
pub fn try_diff_lines(a: &str, b: &str) -> Result<Vec<Edit>, DiffError> {
    let a_lines: Vec<&str> = a.lines().collect();
    let b_lines: Vec<&str> = b.lines().collect();
    let rows = a_lines.len() + 1;
    let columns = b_lines.len() + 1;
    let cells = rows as u128 * columns as u128;
    if cells > MAX_TABLE_CELLS as u128 {
        return Err(DiffError::TooLarge {
            lines_a: a_lines.len(),
            lines_b: b_lines.len(),
            cells,
            limit: MAX_TABLE_CELLS,
        });
    }
    let table = lcs_table(&a_lines, &b_lines, columns);
    Ok(backtrack(&table, &a_lines, &b_lines, columns))
}

/// A flat `sizeof(usize)`-cells-per-entry LCS table, indexed `row * columns + column`.
fn lcs_table(a: &[&str], b: &[&str], columns: usize) -> Vec<usize> {
    let rows = a.len() + 1;
    let mut table = vec![0usize; rows * columns];
    for i in 1..=a.len() {
        for j in 1..=b.len() {
            let index = i * columns + j;
            table[index] = if a[i - 1] == b[j - 1] {
                table[(i - 1) * columns + (j - 1)] + 1
            } else {
                table[(i - 1) * columns + j].max(table[i * columns + j - 1])
            };
        }
    }
    table
}

/// Walk the table back from the bottom-right corner without recursion.
///
/// The walk records edits from the end of the text towards the start, so the result is reversed
/// before returning. This keeps the exact ordering of the original recursive implementation while
/// sidestepping the stack on very long inputs.
fn backtrack(table: &[usize], a: &[&str], b: &[&str], columns: usize) -> Vec<Edit> {
    let mut i = a.len();
    let mut j = b.len();
    let mut edits = Vec::new();
    while i > 0 || j > 0 {
        if i > 0 && j > 0 && a[i - 1] == b[j - 1] {
            edits.push(Edit::Equal(a[i - 1].to_string()));
            i -= 1;
            j -= 1;
        } else if j > 0 && (i == 0 || table[i * columns + j - 1] >= table[(i - 1) * columns + j]) {
            edits.push(Edit::Insert(b[j - 1].to_string()));
            j -= 1;
        } else if i > 0 {
            edits.push(Edit::Delete(a[i - 1].to_string()));
            i -= 1;
        } else {
            break;
        }
    }
    edits.reverse();
    edits
}

#[cfg(test)]
mod tests {
    use super::*;

    fn kinds(edits: &[Edit]) -> Vec<char> {
        edits
            .iter()
            .map(|e| match e {
                Edit::Equal(_) => '=',
                Edit::Delete(_) => '-',
                Edit::Insert(_) => '+',
            })
            .collect()
    }

    #[test]
    fn identical_texts() {
        let edits = diff_lines("a\nb\nc", "a\nb\nc");
        assert_eq!(kinds(&edits), vec!['=', '=', '=']);
    }

    #[test]
    fn one_replacement() {
        let edits = diff_lines("a\nb\nc", "a\nx\nc");
        // Minimal form: delete b, insert x.
        assert_eq!(kinds(&edits), vec!['=', '-', '+', '=']);
    }

    #[test]
    fn empty_vs_nonempty() {
        let edits = diff_lines("", "a\nb");
        assert_eq!(kinds(&edits), vec!['+', '+']);
    }

    #[test]
    fn a_long_insert_backtracks_without_recursion() {
        let b = "line\n".repeat(100_000);
        let edits = try_diff_lines("", &b).expect("one-row table is under the limit");
        assert_eq!(edits.len(), 100_000);
        assert!(edits.iter().all(|edit| matches!(edit, Edit::Insert(_))));
    }

    #[test]
    fn an_oversized_table_is_refused() {
        let a = "a\n".repeat(3_000);
        let b = "b\n".repeat(3_000);
        let error = try_diff_lines(&a, &b).expect_err("9M cells is over the limit");
        assert!(matches!(
            error,
            DiffError::TooLarge {
                lines_a: 3_000,
                lines_b: 3_000,
                limit: MAX_TABLE_CELLS,
                ..
            }
        ));
        // The infallible entry point stays memory-safe with a conservative script.
        let edits = diff_lines(&a, &b);
        assert_eq!(edits.len(), 6_000);
        assert!(edits[..3_000].iter().all(|edit| matches!(edit, Edit::Delete(_))));
        assert!(edits[3_000..].iter().all(|edit| matches!(edit, Edit::Insert(_))));
    }
}
