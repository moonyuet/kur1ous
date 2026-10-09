//! Line-based diff engine used by `.krs` debug/diff tooling.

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

/// Compute a line diff using a longest-common-subsequence table.
pub fn diff_lines(a: &str, b: &str) -> Vec<Edit> {
    let a_lines: Vec<&str> = a.lines().collect();
    let b_lines: Vec<&str> = b.lines().collect();
    let table = lcs_table(&a_lines, &b_lines);

    let mut edits = Vec::new();
    backtrack(&table, &a_lines, &b_lines, a_lines.len(), b_lines.len(), &mut edits);
    edits
}

fn lcs_table(a: &[&str], b: &[&str]) -> Vec<Vec<usize>> {
    let mut table = vec![vec![0usize; b.len() + 1]; a.len() + 1];
    for i in 1..=a.len() {
        for j in 1..=b.len() {
            if a[i - 1] == b[j - 1] {
                table[i][j] = table[i - 1][j - 1] + 1;
            } else {
                table[i][j] = table[i - 1][j].max(table[i][j - 1]);
            }
        }
    }
    table
}

fn backtrack(
    table: &[Vec<usize>],
    a: &[&str],
    b: &[&str],
    i: usize,
    j: usize,
    out: &mut Vec<Edit>,
) {
    if i > 0 && j > 0 && a[i - 1] == b[j - 1] {
        backtrack(table, a, b, i - 1, j - 1, out);
        out.push(Edit::Equal(a[i - 1].to_string()));
    } else if j > 0 && (i == 0 || table[i][j - 1] >= table[i - 1][j]) {
        backtrack(table, a, b, i, j - 1, out);
        out.push(Edit::Insert(b[j - 1].to_string()));
    } else if i > 0 {
        backtrack(table, a, b, i - 1, j, out);
        out.push(Edit::Delete(a[i - 1].to_string()));
    }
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
}
