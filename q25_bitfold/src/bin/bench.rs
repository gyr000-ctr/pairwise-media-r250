use std::time::Instant;

use q25_bitfold::{baseline, measure, scan};

fn load(words: &[u64], scale: f64) -> Vec<u8> {
    let mut out = Vec::with_capacity(24 + words.len() * 8);
    out.extend_from_slice(&(words.len() as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&scale.to_le_bytes());
    for w in words {
        out.extend_from_slice(&w.to_le_bytes());
    }
    out
}

fn xorshift(state: &mut u64) -> u64 {
    let mut x = *state;
    x ^= x << 13;
    x ^= x >> 7;
    x ^= x << 17;
    *state = x;
    x
}

fn main() {
    let n = 1usize << 17;
    let mut st = 29u64;
    let mut words = Vec::with_capacity(n);
    for _ in 0..n {
        words.push(xorshift(&mut st));
    }
    let d = load(&words, 0.5);

    let t0 = Instant::now();
    let base = baseline(&d).unwrap();
    let tb = t0.elapsed().as_secs_f64();

    let mut tn = f64::INFINITY;
    let mut peak = 0usize;
    let mut allocs = 0u64;
    for _ in 0..3 {
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan(&d).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
        peak = mem.peak;
        allocs = mem.allocs;
        std::hint::black_box(rep);
    }
    println!(
        "bitfold bytes={} words={} base_ms={:.3} scan_ms={:.3} ns_per_word={:.2}",
        d.len(),
        n,
        tb * 1e3,
        tn * 1e3,
        tn * 1e9 / n as f64
    );
    println!(
        "bitfold ratio={:.2}x peak_extra={} B allocs={} ones={} digest={} and={:016x} or={:016x} weighted={:.17e}",
        tb / tn.max(1e-9),
        peak,
        allocs,
        base.ones_total,
        base.digest,
        base.and_mask,
        base.or_mask,
        base.weighted
    );
}
