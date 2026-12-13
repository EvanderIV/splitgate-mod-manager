//! sgmm-oodle: decompresses Oodle blocks natively on Linux, for the Splitgate Mod Manager (sgmm/oodle.py).
//!
//! No Wine and no Oodle DLL: the decoding is oozextract (MIT), an open-source reimplementation of Oodle's
//! Kraken / Mermaid / Selkie / Leviathan / LZNA / Bitknit decoders (vendor/oozextract).
//!
//! Same protocol as the Wine helper (../oodle-helper/main.go), on stdin/stdout, little-endian u32, repeated until
//! stdin closes:
//!     request:  compressed size, decompressed size, compressed bytes
//!     answer:   bytes produced (0xFFFFFFFF on failure), then that many bytes
//! Arguments are ignored (the Wine helper takes a DLL path; this one needs none), so the manager can start both
//! the same way.
use std::io::{self, BufReader, BufWriter, Read, Write};
use std::panic;

const MAX_BLOCK: u32 = 64 << 20; // far above UE's 64 KiB blocks: refuse nonsense sizes
const FAILED: u32 = 0xFFFF_FFFF;

fn decompress(src: &[u8], usize_: usize) -> Option<Vec<u8>> {
    // each pak block is a separate Oodle stream: a fresh extractor per block, and a panic is just a failure
    panic::catch_unwind(|| {
        let mut out = vec![0u8; usize_];
        match oozextract::Extractor::new().read_from_slice(src, &mut out) {
            Ok(n) if n == usize_ => Some(out),
            _ => None,
        }
    })
    .ok()
    .flatten()
}

fn main() {
    panic::set_hook(Box::new(|_| {})); // failures are answered on stdout, not printed
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut input = BufReader::with_capacity(1 << 20, stdin.lock());
    let mut output = BufWriter::with_capacity(1 << 20, stdout.lock());
    let mut head = [0u8; 8];
    loop {
        if input.read_exact(&mut head).is_err() {
            let _ = output.flush();
            return; // stdin closed: done
        }
        let csize = u32::from_le_bytes([head[0], head[1], head[2], head[3]]);
        let usize_ = u32::from_le_bytes([head[4], head[5], head[6], head[7]]);
        if csize == 0 || usize_ == 0 || csize > MAX_BLOCK || usize_ > MAX_BLOCK {
            std::process::exit(4);
        }
        let mut src = vec![0u8; csize as usize];
        if input.read_exact(&mut src).is_err() {
            std::process::exit(4);
        }
        let ok = match decompress(&src, usize_ as usize) {
            Some(out) => output.write_all(&usize_.to_le_bytes()).and_then(|_| output.write_all(&out)),
            None => output.write_all(&FAILED.to_le_bytes()),
        };
        if ok.and_then(|_| output.flush()).is_err() {
            return; // the manager went away
        }
    }
}
