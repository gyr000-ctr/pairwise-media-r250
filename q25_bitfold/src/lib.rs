//! 位折叠统计：现状实现与待提速的高频调用段入口。
//!
//! 头 24 字节（全部小端）：字数 u32、标志 u32、保留字段 u32、保留字段 u32、尺度 f64。
//! 载荷：字数 个小端 u64 字；尾部多余字节属于跳过型，忽略并计入 skipped。
//!
//! 汇总口径：全 1 掩码是全部字按位与，有 1 掩码是全部字按位或；逐位计数是 64 个位
//! 位置上置 1 的字数；加权和是 尺度 乘以（逐位计数左移该位号后的整数和）。

use std::alloc::{GlobalAlloc, Layout, System};
use std::cell::Cell;

// ---- 堆分配观测：记录本线程的新增峰值与分配次数 ----

thread_local! {
    static LIVE: Cell<isize> = const { Cell::new(0) };
    static PEAK: Cell<isize> = const { Cell::new(0) };
    static ALLOCS: Cell<u64> = const { Cell::new(0) };
}

pub struct Tracker;

unsafe impl GlobalAlloc for Tracker {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = System.alloc(layout);
        if !p.is_null() {
            count();
            bump(layout.size() as isize);
        }
        p
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        System.dealloc(ptr, layout);
        shrink(layout.size() as isize);
    }

    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        let p = System.realloc(ptr, layout, new_size);
        if !p.is_null() {
            count();
            bump(new_size as isize - layout.size() as isize);
        }
        p
    }
}

fn count() {
    let _ = ALLOCS.try_with(|c| c.set(c.get() + 1));
}

fn bump(d: isize) {
    let _ = LIVE.try_with(|live| {
        let n = live.get() + d;
        live.set(n);
        let _ = PEAK.try_with(|peak| {
            if n > peak.get() {
                peak.set(n);
            }
        });
    });
}

fn shrink(d: isize) {
    let _ = LIVE.try_with(|live| live.set(live.get() - d));
}

#[global_allocator]
static GLOBAL: Tracker = Tracker;

/// 一次调用的分配记账。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Mem {
    pub peak: usize,
    pub allocs: u64,
}

/// 在闭包执行期间记录本线程的新增分配峰值与分配次数。
pub fn measure<R>(f: impl FnOnce() -> R) -> (R, Mem) {
    let base = LIVE.with(|c| c.get());
    PEAK.with(|p| p.set(base));
    ALLOCS.with(|c| c.set(0));
    let r = f();
    let peak = PEAK.with(|p| p.get());
    let allocs = ALLOCS.with(|c| c.get());
    (r, Mem { peak: (peak - base).max(0) as usize, allocs })
}

// ---- 错误码 ----

#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Code {
    /// 头部声明的字数超过 1048576。
    CountTooLarge = 51001,
    /// 头部不足 24 字节。
    HeaderTooShort = 51002,
    /// 标志字段非零。
    FlagsNotZero = 51003,
    /// 保留字段非零。
    ReservedNotZero = 51004,
    /// 载荷字节数少于声明所需。
    PayloadTooShort = 51005,
    /// 尺度非有限。
    BadScale = 51006,
}

/// 统计结果：掩码、逐位计数汇总与加权和。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Report {
    pub words: u64,
    pub and_mask: u64,
    pub or_mask: u64,
    pub ones_total: u64,
    pub digest: u64,
    pub max_bit: u64,
    pub zero_bits: u64,
    pub weighted: f64,
    pub skipped: u64,
}

pub const MAX_WORDS: usize = 1_048_576;

fn header(data: &[u8]) -> Result<(usize, f64, usize), Code> {
    if data.len() < 24 {
        return Err(Code::HeaderTooShort);
    }
    let count = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
    let flags = u32::from_le_bytes([data[4], data[5], data[6], data[7]]);
    let res_a = u32::from_le_bytes([data[8], data[9], data[10], data[11]]);
    let res_b = u32::from_le_bytes([data[12], data[13], data[14], data[15]]);
    let scale = f64::from_le_bytes([
        data[16], data[17], data[18], data[19], data[20], data[21], data[22], data[23],
    ]);
    if count > MAX_WORDS {
        return Err(Code::CountTooLarge);
    }
    if flags != 0 {
        return Err(Code::FlagsNotZero);
    }
    if res_a != 0 || res_b != 0 {
        return Err(Code::ReservedNotZero);
    }
    if !scale.is_finite() {
        return Err(Code::BadScale);
    }
    let need = count * 8;
    if data.len() - 24 < need {
        return Err(Code::PayloadTooShort);
    }
    Ok((count, scale, need))
}

fn empty_report(skipped: u64) -> Report {
    Report {
        words: 0,
        and_mask: 0,
        or_mask: 0,
        ones_total: 0,
        digest: 0,
        max_bit: 0,
        zero_bits: 0,
        weighted: 0.0,
        skipped,
    }
}

fn plane_ones(plane: &[u8]) -> u64 {
    let mut c = 0u64;
    for bit in plane {
        if *bit != 0 {
            c += 1;
        }
    }
    c
}

fn plane_all(plane: &[u8]) -> bool {
    let mut all = true;
    for bit in plane {
        all &= *bit != 0;
    }
    all
}

fn plane_any(plane: &[u8]) -> bool {
    let mut any = false;
    for bit in plane {
        any |= *bit != 0;
    }
    any
}

fn plane_weighted(plane: &[u8], b: usize) -> u128 {
    let mut c = 0u128;
    for bit in plane {
        if *bit != 0 {
            c += 1;
        }
    }
    c << b
}

/// 现状实现：先把每个字摊成 64 张逐位平面表，再逐平面重扫一遍统计与掩码。
pub fn baseline(data: &[u8]) -> Result<Report, Code> {
    let (count, scale, need) = header(data)?;
    let body = &data[24..24 + need];
    let skipped = (data.len() - 24 - need) as u64;
    let n = count;
    let mut planes: Vec<Vec<u8>> = (0..64).map(|_| Vec::with_capacity(n)).collect();
    let mut and_mask = u64::MAX;
    let mut or_mask = 0u64;
    for i in 0..n {
        let mut buf = [0u8; 8];
        buf.copy_from_slice(&body[i * 8..i * 8 + 8]);
        let w = u64::from_le_bytes(buf);
        and_mask &= w;
        or_mask |= w;
        for b in 0..64usize {
            planes[b].push(((w >> b) & 1) as u8);
        }
    }
    if n == 0 {
        and_mask = 0;
        or_mask = 0;
    }
    let mut rep = empty_report(skipped);
    rep.words = n as u64;
    rep.and_mask = and_mask;
    rep.or_mask = or_mask;
    let mut best = 0u64;
    for b in 0..64usize {
        let c = plane_ones(&planes[b]);
        if c > best {
            best = c;
            rep.max_bit = b as u64;
        }
        if c == 0 {
            rep.zero_bits += 1;
        }
        rep.ones_total += c;
        rep.digest ^= c;
    }
    if n > 0 {
        for b in 0..64usize {
            let and_b = plane_all(&planes[b]);
            let or_b = plane_any(&planes[b]);
            if and_b {
                rep.and_mask |= 1u64 << b;
            } else {
                rep.and_mask &= !(1u64 << b);
            }
            if or_b {
                rep.or_mask |= 1u64 << b;
            } else {
                rep.or_mask &= !(1u64 << b);
            }
        }
    }
    let mut weighted: u128 = 0;
    for b in 0..64usize {
        weighted += plane_weighted(&planes[b], b);
    }
    if n == 0 {
        rep.zero_bits = 64;
        rep.max_bit = 0;
    }
    rep.weighted = (weighted as f64) * scale;
    Ok(rep)
}

// ---- 待实现 ----

/// 64×64 位矩阵原地转置（分治交换：第 j 阶段把 A[k] 的高 j 位块与
/// A[k+j] 的低 j 位块互换）。转置后第 b 行的第 i 位等于转置前第 i 行的第 b 位。
fn transpose64(a: &mut [u64; 64]) {
    const STAGES: [(usize, u64); 6] = [
        (32, 0x0000_0000_FFFF_FFFF),
        (16, 0x0000_FFFF_0000_FFFF),
        (8, 0x00FF_00FF_00FF_00FF),
        (4, 0x0F0F_0F0F_0F0F_0F0F),
        (2, 0x3333_3333_3333_3333),
        (1, 0x5555_5555_5555_5555),
    ];
    for &(j, m) in &STAGES {
        let mut k = 0usize;
        while k < 64 {
            for i in k..k + j {
                let t = ((a[i] >> j) ^ a[i + j]) & m;
                a[i] ^= t << j;
                a[i + j] ^= t;
            }
            k += 2 * j;
        }
    }
}

/// 返回字数、全 1 掩码、有 1 掩码、逐位置位总数、逐位计数异或、计数最大的位号、
/// 零计数位数、尺度乘整数加权和与尾部多余字节数；错误码见 Code。
/// 字数为 0 时掩码与各项计数都为 0、零计数位数为 64。
pub fn scan(data: &[u8]) -> Result<Report, Code> {
    let (count, scale, need) = header(data)?;
    let body = &data[24..24 + need];
    let skipped = (data.len() - 24 - need) as u64;

    // 全部状态驻留栈上：单次调用堆分配 0 次。
    let mut counts = [0u64; 64];
    let mut and_mask = u64::MAX;
    let mut or_mask = 0u64;
    let mut ones_total = 0u64;

    // 主循环：每次装 64 个字，转置后第 b 行的 popcount 即该位上的置位字数。
    let mut block = [0u64; 64];
    let mut chunks = body.chunks_exact(512);
    for chunk in &mut chunks {
        let chunk: &[u8; 512] = chunk.try_into().unwrap();
        for j in 0..64 {
            let w = u64::from_le_bytes(chunk[j * 8..j * 8 + 8].try_into().unwrap());
            and_mask &= w;
            or_mask |= w;
            block[j] = w;
        }
        transpose64(&mut block);
        for b in 0..64 {
            let c = block[b].count_ones() as u64;
            counts[b] += c;
            ones_total += c;
        }
    }
    // 尾部不足 64 个字：逐字按置位展开累加。
    for w8 in chunks.remainder().chunks_exact(8) {
        let mut w = u64::from_le_bytes(w8.try_into().unwrap());
        and_mask &= w;
        or_mask |= w;
        ones_total += w.count_ones() as u64;
        while w != 0 {
            counts[w.trailing_zeros() as usize] += 1;
            w &= w - 1;
        }
    }
    if count == 0 {
        and_mask = 0;
    }

    let mut rep = empty_report(skipped);
    rep.words = count as u64;
    rep.and_mask = and_mask;
    rep.or_mask = or_mask;
    rep.ones_total = ones_total;
    let mut best = 0u64;
    let mut weighted: u128 = 0;
    for b in 0..64usize {
        let c = counts[b];
        rep.digest ^= c;
        if c == 0 {
            rep.zero_bits += 1;
        }
        if c > best {
            best = c;
            rep.max_bit = b as u64;
        }
        weighted += (c as u128) << b;
    }
    rep.weighted = (weighted as f64) * scale;
    Ok(rep)
}
