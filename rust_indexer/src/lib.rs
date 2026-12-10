use pyo3::prelude::*;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use walkdir::WalkDir;

const SKIP_DIRS: &[&str] = &[
    ".git", ".cache", ".local", ".config", ".venv", "venv",
    "node_modules", "__pycache__", "snap", ".mozilla", ".npm",
    ".cargo", ".rustup", "build", "dist", "target", "locales",
];

const TEXT_EXTS: &[&str] = &["txt", "md", "py", "json", "csv", "log", "yaml", "yml", "toml", "sh"];

struct FileEntry {
    path: String,
    name_lower: String,
    stem_lower: String,
    depth: usize,
    is_file: bool,
}

static INDEX: Mutex<Vec<FileEntry>> = Mutex::new(Vec::new());

fn should_skip(name: &str) -> bool {
    name.starts_with('.') || SKIP_DIRS.contains(&name)
}

fn fuzzy_score(query: &str, target: &str) -> f64 {
    if query.is_empty() || target.is_empty() {
        return 0.0;
    }
    if query == target {
        return 100.0;
    }
    if target.contains(query) {
        let ratio = query.len() as f64 / target.len() as f64;
        return 85.0 + 14.0 * ratio;
    }
    // Token overlap + ordered subsequence bonus
    let q_tokens: Vec<&str> = query.split_whitespace().collect();
    if !q_tokens.is_empty() {
        let matched = q_tokens.iter().filter(|t| target.contains(*t)).count();
        if matched == q_tokens.len() {
            return 88.0;
        }
        if matched > 0 {
            let base = 60.0 + 25.0 * (matched as f64 / q_tokens.len() as f64);
            return base;
        }
    }
    // Character subsequence score
    let mut qi = query.chars().peekable();
    let mut hits = 0usize;
    for tc in target.chars() {
        if let Some(&qc) = qi.peek() {
            if qc == tc {
                hits += 1;
                qi.next();
            }
        }
    }
    if hits == query.len() {
        return 72.0 + 10.0 * (query.len() as f64 / target.len().max(1) as f64);
    }
    0.0
}

#[pyfunction]
fn build_index(roots: Vec<String>, max_depth: usize) -> PyResult<usize> {
    let mut entries = Vec::with_capacity(4096);
    let mut seen = HashSet::new();

    for (idx, root_str) in roots.iter().enumerate() {
        let root = PathBuf::from(root_str);
        if !root.is_dir() {
            continue;
        }
        // Last root (HOME) only walks depth 1 to avoid duplicating subdirs
        let limit = if idx + 1 == roots.len() && roots.len() > 1 { 1 } else { max_depth };
        let walker = WalkDir::new(&root)
            .max_depth(limit)
            .into_iter()
            .filter_entry(|e| {
                if e.depth() == 0 {
                    return true;
                }
                e.file_name().to_str().map(|n| !should_skip(n)).unwrap_or(false)
            });

        for entry in walker.flatten() {
            if entry.depth() == 0 {
                continue;
            }
            let p = entry.path();
            let p_str = match p.to_str() {
                Some(s) => s.to_string(),
                None => continue,
            };
            if !seen.insert(p_str.clone()) {
                continue;
            }
            let name_lower = entry.file_name().to_string_lossy().to_lowercase();
            let is_file = entry.file_type().is_file();
            let stem_lower = if is_file {
                p.file_stem()
                    .map(|s| s.to_string_lossy().to_lowercase())
                    .unwrap_or_else(|| name_lower.clone())
            } else {
                name_lower.clone()
            };
            entries.push(FileEntry {
                path: p_str,
                name_lower,
                stem_lower,
                depth: entry.depth(),
                is_file,
            });
        }
    }

    let count = entries.len();
    let mut guard = INDEX.lock().unwrap();
    *guard = entries;
    Ok(count)
}

#[pyfunction]
fn search_files(query: &str, limit: usize) -> PyResult<Vec<(String, f64)>> {
    let q = query.trim().to_lowercase();
    if q.len() < 3 {
        return Ok(Vec::new());
    }
    let guard = INDEX.lock().unwrap();
    let mut scored: Vec<(String, f64)> = guard
        .iter()
        .filter_map(|e| {
            let s = fuzzy_score(&q, &e.name_lower).max(fuzzy_score(&q, &e.stem_lower));
            let s = s - (e.depth as f64) * 1.5;
            if s >= 74.0 {
                Some((e.path.clone(), s))
            } else {
                None
            }
        })
        .collect();

    scored.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap_or(std::cmp::Ordering::Equal));
    scored.truncate(limit);
    Ok(scored)
}

#[pyfunction]
fn search_content(query: &str, limit: usize) -> PyResult<Vec<(String, String)>> {
    let q = query.trim().to_lowercase();
    if q.len() < 3 {
        return Ok(Vec::new());
    }
    let guard = INDEX.lock().unwrap();
    let mut results = Vec::new();
    for e in guard.iter() {
        if !e.is_file {
            continue;
        }
        let ext = Path::new(&e.path)
            .extension()
            .and_then(|s| s.to_str())
            .map(|s| s.to_lowercase())
            .unwrap_or_default();
        if !TEXT_EXTS.contains(&ext.as_str()) {
            continue;
        }
        if let Ok(meta) = fs::metadata(&e.path) {
            if meta.len() > 256_000 {
                continue;
            }
        }
        if let Ok(content) = fs::read_to_string(&e.path) {
            let lower = content.to_lowercase();
            if let Some(pos) = lower.find(&q) {
                let start = content.floor_char_boundary(pos.saturating_sub(60));
                let end = content.ceil_char_boundary((pos + q.len() + 120).min(content.len()));
                let snippet = content[start..end].replace('\n', " ").trim().to_string();
                results.push((e.path.clone(), snippet));
                if results.len() >= limit {
                    break;
                }
            }
        }
    }
    Ok(results)
}

#[pymodule]
fn delilah_fast(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(build_index, m)?)?;
    m.add_function(wrap_pyfunction!(search_files, m)?)?;
    m.add_function(wrap_pyfunction!(search_content, m)?)?;
    Ok(())
}
