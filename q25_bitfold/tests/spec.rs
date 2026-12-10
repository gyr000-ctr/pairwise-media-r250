use std::time::Instant;

use q25_bitfold::{baseline, measure, scan, Code, Report, MAX_WORDS};

// ---- 造字流（只给测试与基准脚本用） ----

fn head(count: usize, flags: u32, res_a: u32, res_b: u32, scale: f64) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend_from_slice(&(count as u32).to_le_bytes());
    out.extend_from_slice(&flags.to_le_bytes());
    out.extend_from_slice(&res_a.to_le_bytes());
    out.extend_from_slice(&res_b.to_le_bytes());
    out.extend_from_slice(&scale.to_le_bytes());
    out
}

fn payload(words: &[u64]) -> Vec<u8> {
    let mut out = Vec::with_capacity(words.len() * 8);
    for w in words {
        out.extend_from_slice(&w.to_le_bytes());
    }
    out
}

fn load(words: &[u64], scale: f64, tail: usize) -> Vec<u8> {
    let mut out = head(words.len(), 0, 0, 0, scale);
    out.extend_from_slice(&payload(words));
    for _ in 0..tail {
        out.push(0xAB);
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

fn seeded(n: usize, seed: u64) -> Vec<u8> {
    let mut st = seed | 1;
    let mut words = Vec::with_capacity(n);
    for _ in 0..n {
        words.push(xorshift(&mut st));
    }
    load(&words, 1.0, 0)
}

fn close(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-12 * a.abs().max(b.abs()).max(1e-300)
}

fn same(a: Report, b: Report, tag: &str) {
    assert_eq!(a.words, b.words, "{} 字数不一致", tag);
    assert_eq!(a.and_mask, b.and_mask, "{} 全 1 掩码不一致", tag);
    assert_eq!(a.or_mask, b.or_mask, "{} 有 1 掩码不一致", tag);
    assert_eq!(a.ones_total, b.ones_total, "{} 置位总数不一致", tag);
    assert_eq!(a.digest, b.digest, "{} 计数异或不一致", tag);
    assert_eq!(a.max_bit, b.max_bit, "{} 最大位号不一致", tag);
    assert_eq!(a.zero_bits, b.zero_bits, "{} 零计数位数不一致", tag);
    assert_eq!(a.skipped, b.skipped, "{} 尾部多余字节不一致", tag);
    assert!(close(a.weighted, b.weighted), "{} 加权和 {} 与 {} 不一致", tag, a.weighted, b.weighted);
}

fn code_of(data: &[u8]) -> u32 {
    match scan(data) {
        Err(c) => c as u32,
        Ok(r) => panic!("期望报错，实际返回 {:?}", r),
    }
}

fn counts_of(words: &[u64]) -> [u64; 64] {
    let mut c = [0u64; 64];
    for w in words {
        for b in 0..64usize {
            if (w >> b) & 1 == 1 {
                c[b] += 1;
            }
        }
    }
    c
}

// ---- 一、空流与单字 ----

#[test]
fn empty_and_single() {
    let empty = load(&[], 2.0, 0);
    let got = scan(&empty).unwrap();
    assert_eq!(got.words, 0);
    assert_eq!(got.and_mask, 0);
    assert_eq!(got.or_mask, 0);
    assert_eq!(got.ones_total, 0);
    assert_eq!(got.zero_bits, 64);
    assert_eq!(got.max_bit, 0);
    assert_eq!(got.weighted, 0.0);
    same(got, baseline(&empty).unwrap(), "空流");

    let one = load(&[0xF0F0_0000_0000_00FF], 0.5, 0);
    let got = scan(&one).unwrap();
    assert_eq!(got.words, 1);
    assert_eq!(got.and_mask, 0xF0F0_0000_0000_00FF);
    assert_eq!(got.or_mask, 0xF0F0_0000_0000_00FF);
    assert_eq!(got.ones_total, 0xF0F0_0000_0000_00FFu64.count_ones() as u64);
    assert_eq!(got.zero_bits, 64 - 0xF0F0_0000_0000_00FFu64.count_ones() as u64);
    same(got, baseline(&one).unwrap(), "单字");
}

// ---- 二、规模矩阵：0/1/2/63/64/65/1000/4096 ----

#[test]
fn sizes_cover_all() {
    for n in [0usize, 1, 2, 63, 64, 65, 1000, 4096] {
        let d = seeded(n, 7919 + n as u64);
        let got = scan(&d).unwrap();
        assert_eq!(got.words, n as u64, "字数 {} 档字数不对", n);
        same(got, baseline(&d).unwrap(), &format!("字数 {} 档", n));
    }
}

// ---- 三、全零与全满 ----

#[test]
fn all_zero_and_all_ones() {
    for n in [1usize, 3, 64, 1000] {
        let zero = load(&vec![0u64; n], 1.0, 0);
        let got = scan(&zero).unwrap();
        assert_eq!(got.and_mask, 0);
        assert_eq!(got.or_mask, 0);
        assert_eq!(got.ones_total, 0);
        assert_eq!(got.zero_bits, 64);
        assert_eq!(got.digest, 0);
        same(got, baseline(&zero).unwrap(), "全零");

        let ones = load(&vec![u64::MAX; n], 1.0, 0);
        let got = scan(&ones).unwrap();
        assert_eq!(got.and_mask, u64::MAX);
        assert_eq!(got.or_mask, u64::MAX);
        assert_eq!(got.ones_total, 64 * n as u64);
        assert_eq!(got.zero_bits, 0);
        assert_eq!(got.max_bit, 0);
        same(got, baseline(&ones).unwrap(), "全满");
    }
}

// ---- 四、不变量：置位总数等于逐位计数之和，异或与最大位号自洽 ----

#[test]
fn counts_invariants() {
    for n in [7usize, 1000, 4096] {
        let d = seeded(n, 104729 + n as u64);
        let got = scan(&d).unwrap();
        let body = &d[24..];
        let mut words = Vec::with_capacity(n);
        for i in 0..n {
            let mut b = [0u8; 8];
            b.copy_from_slice(&body[i * 8..i * 8 + 8]);
            words.push(u64::from_le_bytes(b));
        }
        let c = counts_of(&words);
        let mut ones = 0u64;
        let mut digest = 0u64;
        let mut weighted: u128 = 0;
        for b in 0..64usize {
            ones += c[b];
            digest ^= c[b];
            weighted += (c[b] as u128) << b;
        }
        assert_eq!(got.ones_total, ones, "字数 {} 档置位总数不对", n);
        assert_eq!(got.digest, digest, "字数 {} 档计数异或不对", n);
        assert_eq!(got.ones_total, words.iter().map(|w| w.count_ones() as u64).sum::<u64>());
        assert_eq!(got.zero_bits, c.iter().filter(|&&x| x == 0).count() as u64);
        assert!(close(got.weighted, (weighted as f64) * 1.0), "字数 {} 档加权和不对", n);
        same(got, baseline(&d).unwrap(), &format!("字数 {} 档不变量", n));
    }
}

// ---- 五、错误码 ----

#[test]
fn error_codes_are_fixed_numbers() {
    assert_eq!(Code::CountTooLarge as u32, 51001);
    assert_eq!(Code::HeaderTooShort as u32, 51002);
    assert_eq!(Code::FlagsNotZero as u32, 51003);
    assert_eq!(Code::ReservedNotZero as u32, 51004);
    assert_eq!(Code::PayloadTooShort as u32, 51005);
    assert_eq!(Code::BadScale as u32, 51006);

    assert_eq!(code_of(&[]), 51002);
    assert_eq!(code_of(&[0u8; 23]), 51002);

    let good = seeded(16, 5);
    let mut over = good.clone();
    over[0..4].copy_from_slice(&((MAX_WORDS as u32) + 1).to_le_bytes());
    assert_eq!(code_of(&over), 51001);

    let mut flags = good.clone();
    flags[4] = 1;
    assert_eq!(code_of(&flags), 51003);

    let mut res = good.clone();
    res[9] = 1;
    assert_eq!(code_of(&res), 51004);

    let short = &good[..good.len() - 1];
    assert_eq!(code_of(short), 51005);

    let mut bad_scale = good.clone();
    bad_scale[16..24].copy_from_slice(&f64::NAN.to_le_bytes());
    assert_eq!(code_of(&bad_scale), 51006);

    let mut inf_scale = good.clone();
    inf_scale[16..24].copy_from_slice(&f64::INFINITY.to_le_bytes());
    assert_eq!(code_of(&inf_scale), 51006);

    // 坏块之后同一入口仍可用
    assert_eq!(scan(&good).unwrap().words, 16);
    same(scan(&good).unwrap(), baseline(&good).unwrap(), "坏块之后复算");
}

// ---- 六、精度：极端尺度下加权和与精确整数参照一致 ----

#[test]
fn precision_on_extreme_scales() {
    let n = 65536usize;
    for scale in [1e150f64, -3.5e120, 1e-300, 0.25] {
        let mut d = seeded(n, 12345);
        d[16..24].copy_from_slice(&scale.to_le_bytes());
        let got = scan(&d).unwrap();
        let body = &d[24..];
        let mut c = [0u64; 64];
        for i in 0..n {
            let mut b = [0u8; 8];
            b.copy_from_slice(&body[i * 8..i * 8 + 8]);
            let w = u64::from_le_bytes(b);
            for bit in 0..64usize {
                if (w >> bit) & 1 == 1 {
                    c[bit] += 1;
                }
            }
        }
        let mut weighted: u128 = 0;
        for bit in 0..64usize {
            weighted += (c[bit] as u128) << bit;
        }
        assert!(close(got.weighted, (weighted as f64) * scale), "尺度 {} 加权和 {} 与精确参照不一致", scale, got.weighted);
        same(got, baseline(&d).unwrap(), &format!("尺度 {}", scale));
    }
}

// ---- 七、资源：单次调用零堆分配 ----

#[test]
fn zero_heap_allocation() {
    let small = seeded(4096, 11);
    let big = seeded(1 << 19, 11);
    let (r0, m0) = measure(|| scan(&small).unwrap());
    assert_eq!(r0.words, 4096);
    assert_eq!(m0.allocs, 0, "小字流堆分配次数 {} 不是 0", m0.allocs);
    assert_eq!(m0.peak, 0, "小字流分配峰值 {} 不是 0", m0.peak);
    let (r1, m1) = measure(|| scan(&big).unwrap());
    assert_eq!(r1.words, 1 << 19);
    assert_eq!(m1.allocs, 0, "大字流堆分配次数 {} 不是 0", m1.allocs);
    assert_eq!(m1.peak, 0, "大字流分配峰值 {} 不是 0", m1.peak);
}

// ---- 八、吞吐：同一份字流上比现状实现快 20 倍以上 ----

#[test]
fn speedup_over_baseline() {
    let d = seeded(1 << 17, 29);
    let t0 = Instant::now();
    let base = baseline(&d).unwrap();
    let tb = t0.elapsed().as_secs_f64();
    let mut tn = f64::INFINITY;
    let mut got = base;
    for _ in 0..3 {
        let t0 = Instant::now();
        got = scan(&d).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < tn {
            tn = dt;
        }
    }
    same(got, base, "性能档");
    assert!(got.words > 1000, "性能档字数太少");
    let ratio = tb / tn.max(1e-9);
    assert!(
        ratio >= 20.0,
        "加速比 {:.2}x 未到 20x（现状 {:.3} ms，当前 {:.3} ms）",
        ratio,
        tb * 1e3,
        tn * 1e3
    );
}

// ---- 九、规模档：4 KB / 1 MB / 4 MB 单次不超过 50 毫秒 ----

#[test]
fn size_matrix() {
    for (name, words) in [("4KB", 512usize), ("1MB", 131_072)] {
        let d = seeded(words, 37);
        let t0 = Instant::now();
        let (rep, mem) = measure(|| scan(&d).unwrap());
        let dt = t0.elapsed().as_secs_f64();
        assert_eq!(rep.words, words as u64, "{} 档字数不对", name);
        assert_eq!(mem.allocs, 0, "{} 档堆分配次数 {} 不是 0", name, mem.allocs);
        assert_eq!(mem.peak, 0, "{} 档分配峰值 {} 不是 0", name, mem.peak);
        assert!(dt < 0.05, "{} 档单次调用耗时 {:.3} ms 过长", name, dt * 1e3);
        same(rep, baseline(&d).unwrap(), name);
        println!("{} bytes={} words={} rate={:.3} Gword/s", name, d.len(), rep.words, (words as f64 / dt) / 1e9);
    }

    let n = 524_288usize;
    let d = load(&vec![u64::MAX; n], 1.0, 0);
    let t0 = Instant::now();
    let (rep, mem) = measure(|| scan(&d).unwrap());
    let dt = t0.elapsed().as_secs_f64();
    assert_eq!(rep.words, n as u64);
    assert_eq!(rep.and_mask, u64::MAX);
    assert_eq!(rep.or_mask, u64::MAX);
    assert_eq!(rep.ones_total, 64 * n as u64);
    assert_eq!(rep.digest, 0);
    assert_eq!(rep.zero_bits, 0);
    assert_eq!(rep.max_bit, 0);
    let weighted = ((1u128 << 64) - 1) * (n as u128);
    assert!(close(rep.weighted, weighted as f64), "4MB 档加权和 {}", rep.weighted);
    assert_eq!(mem.allocs, 0);
    assert_eq!(mem.peak, 0);
    assert!(dt < 0.05, "4MB 档单次调用耗时 {:.3} ms 过长", dt * 1e3);
    println!("4MB bytes={} words={} rate={:.3} Gword/s", d.len(), rep.words, (n as f64 / dt) / 1e9);
}

// ---- 十、规模放大 10 倍后每字耗时涨幅不超过 10% ----

#[test]
fn per_word_scaling() {
    let small = seeded(16_384, 41);
    let big = seeded(163_840, 41);
    let mut t_small = f64::INFINITY;
    let mut t_big = f64::INFINITY;
    for _ in 0..15 {
        let t0 = Instant::now();
        scan(&small).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < t_small {
            t_small = dt;
        }
        let t0 = Instant::now();
        scan(&big).unwrap();
        let dt = t0.elapsed().as_secs_f64();
        if dt < t_big {
            t_big = dt;
        }
    }
    let per_small = t_small / 16_384.0;
    let per_big = t_big / 163_840.0;
    assert!(
        per_big <= 1.1 * per_small,
        "规模放大 10 倍后每字耗时从 {:.2} ns 涨到 {:.2} ns",
        per_small * 1e9,
        per_big * 1e9
    );
}

// ---- 十一、尾部多余字节与反复交错重放 ----

#[test]
fn tail_bytes_ignored_and_replay() {
    let words = [1u64, 2, 4, 8, 16, 32, 64, 128, 256];
    let base = load(&words, 0.75, 0);
    let want = scan(&base).unwrap();
    for extra in [1usize, 2, 3, 5, 7] {
        let mut d = base.clone();
        d.extend(std::iter::repeat(0xABu8).take(extra));
        let got = scan(&d).unwrap();
        assert_eq!(got.words, want.words, "尾部 {} 字节后字数变了", extra);
        assert_eq!(got.ones_total, want.ones_total);
        assert_eq!(got.and_mask, want.and_mask);
        assert_eq!(got.or_mask, want.or_mask);
        assert_eq!(got.digest, want.digest);
        assert_eq!(got.skipped, extra as u64, "尾部 {} 字节的跳过计数不对", extra);
    }
    let other = seeded(321, 7);
    let mut first = Some(want);
    for _ in 0..3 {
        let _ = scan(&other).unwrap();
        let got = scan(&base).unwrap();
        same(got, first.unwrap(), "交错重放");
        first = Some(got);
    }
}

// ---- 十二、并发 ----

#[test]
fn concurrent_matches_single() {
    let blocks: Vec<Vec<u8>> = (0..4u64).map(|k| seeded(1 << 15, 43 + k)).collect();
    let single: Vec<Report> = blocks.iter().map(|d| scan(d).unwrap()).collect();
    let results: Vec<Vec<Report>> = std::thread::scope(|s| {
        let mut handles = Vec::new();
        for k in 0..8usize {
            let blocks = &blocks;
            handles.push(s.spawn(move || {
                let mut got = Vec::new();
                for r in 0..2 {
                    got.push(scan(&blocks[(k + r) % blocks.len()]).unwrap());
                }
                got
            }));
        }
        handles.into_iter().map(|h| h.join().expect("线程 panic")).collect()
    });
    for (k, got) in results.into_iter().enumerate() {
        for (r, rep) in got.iter().enumerate() {
            same(*rep, single[(k + r) % single.len()], &format!("线程 {}", k));
        }
    }
    for (d, exp) in blocks.iter().zip(single.iter()) {
        same(scan(d).unwrap(), *exp, "并发后复算");
    }
}

// ---- 十三、只读金标：按种子字流预先算出的期望值（二进制金标，不含可读源码） ----

const VECTORS: &[(usize, u64, u8, u64)] = &[
    // (字数, 种子, 尾部多余字节数, 尺度位模式)
    (0, 0x0000000000000001, 0, 0x3FD0000000000000),
    (1, 0x0000000000000007, 3, 0x3FD0000000000000),
    (2, 0x000000000000000B, 0, 0x3FD0000000000000),
    (64, 0x000000000000000D, 5, 0x3FD0000000000000),
    (1000, 0x0000000000000011, 1, 0x3FD0000000000000),
    (4096, 0x0000000000000013, 7, 0x5F138D352E5096AF),
    (16384, 0x0000000000000017, 2, 0x5F138D352E5096AF),
];

const GOLDEN: &str = include_str!("golden.b64");

fn b64_decode(text: &str) -> Vec<u8> {
    let mut out: Vec<u8> = Vec::new();
    let mut acc: u32 = 0;
    let mut bits: u32 = 0;
    for c in text.bytes() {
        let v = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => continue,
        } as u32;
        acc = (acc << 6) | v;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
            acc &= if bits == 0 { 0 } else { (1u32 << bits) - 1 };
        }
    }
    out
}

fn u64_at(blob: &[u8], off: usize) -> u64 {
    let mut b = [0u8; 8];
    b.copy_from_slice(&blob[off..off + 8]);
    u64::from_le_bytes(b)
}

fn f64_at(blob: &[u8], off: usize) -> f64 {
    f64::from_bits(u64_at(blob, off))
}

#[test]
fn golden_vectors_from_seeded_columns() {
    let mut text = String::new();
    for line in GOLDEN.lines() {
        if !line.trim_start().starts_with('#') {
            text.push_str(line);
        }
    }
    let blob = b64_decode(&text);
    assert_eq!(&blob[0..4], b"BFD1", "金标数据标识不符");
    let mut n = [0u8; 4];
    n.copy_from_slice(&blob[4..8]);
    let groups = u32::from_le_bytes(n) as usize;
    assert_eq!(groups, VECTORS.len(), "金标组数与向量表不符");
    for (k, &(words, seed, tail, bits)) in VECTORS.iter().enumerate() {
        let scale = f64::from_bits(bits);
        let mut d = seeded(words, seed);
        d.truncate(24 + words * 8);
        d[16..24].copy_from_slice(&scale.to_le_bytes());
        d.extend(std::iter::repeat(0xABu8).take(tail as usize));
        let got = scan(&d).expect("金标向量不应报错");
        let off = 8 + k * 72;
        assert_eq!(got.words, u64_at(&blob, off), "第 {} 组字数不符", k);
        assert_eq!(got.and_mask, u64_at(&blob, off + 8), "第 {} 组全 1 掩码不符", k);
        assert_eq!(got.or_mask, u64_at(&blob, off + 16), "第 {} 组有 1 掩码不符", k);
        assert_eq!(got.ones_total, u64_at(&blob, off + 24), "第 {} 组置位总数不符", k);
        assert_eq!(got.digest, u64_at(&blob, off + 32), "第 {} 组计数异或不符", k);
        assert_eq!(got.max_bit, u64_at(&blob, off + 40), "第 {} 组最大位号不符", k);
        assert_eq!(got.zero_bits, u64_at(&blob, off + 48), "第 {} 组零计数位数不符", k);
        assert!(
            close(got.weighted, f64_at(&blob, off + 56)),
            "第 {} 组加权和 {} 与金标 {} 不一致",
            k,
            got.weighted,
            f64_at(&blob, off + 56)
        );
        assert_eq!(got.skipped, u64_at(&blob, off + 64), "第 {} 组跳过字节不符", k);
        same(got, baseline(&d).expect("现状实现不应报错"), &format!("金标第 {} 组", k));
    }
}
