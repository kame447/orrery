//! Thin, offline C ABI for chibi-runtime v0.2.0 (2f92f5b1). No paths or logging at runtime.
#![deny(unsafe_op_in_unsafe_fn)]

use std::{panic::{AssertUnwindSafe, catch_unwind}, ptr, slice};

#[cfg(all(feature = "native", feature = "fixture"))]
compile_error!("native and fixture are mutually exclusive");
#[cfg(not(any(feature = "native", feature = "fixture", test)))]
compile_error!("select native for a real build; fixture is not a voice implementation");

const MAX_TEXT: usize = 8192;
const MAX_JSON: usize = 128 * 1024;
const MAX_TOKENS: usize = 4096;
const MAX_PCM: usize = 24_000 * 45;

#[repr(C)]
pub struct Buffer<T> {
    pub ptr: *mut T,
    pub len: usize,
}

pub type ChibiBytes = Buffer<u8>;
pub type ChibiPCM = Buffer<f32>;

fn empty<T>() -> Buffer<T> {
    Buffer { ptr: ptr::null_mut(), len: 0 }
}

// The C caller provides a writable, aligned, nonoverlapping output and valid input slices
// for the entire call. If it owns an earlier output, it must free that before reusing it.
unsafe fn call<T>(
    out: *mut Buffer<T>,
    cap: usize,
    f: impl FnOnce() -> Option<Vec<T>>,
) -> i32 {
    if out.is_null() || !out.is_aligned() {
        return 0;
    }
    unsafe { out.write(empty()) };
    let Some(data) = catch_unwind(AssertUnwindSafe(f)).ok().flatten() else {
        return 0;
    };
    if data.is_empty() || data.len() > cap {
        return 0;
    }
    let len = data.len();
    let data = Box::into_raw(data.into_boxed_slice()).cast::<T>();
    unsafe { out.write(Buffer { ptr: data, len }) };
    1
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_catalog(out: *mut ChibiBytes) -> i32 {
    unsafe { call(out, MAX_JSON, engine::catalog) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_read(text: *const u8, len: usize, out: *mut ChibiBytes) -> i32 {
    unsafe {
        call(out, MAX_JSON, || {
            if text.is_null() || len == 0 || len > MAX_TEXT {
                return None;
            }
            let utf8 = std::str::from_utf8(slice::from_raw_parts(text, len)).ok()?.trim();
            if utf8.is_empty() || utf8.chars().any(char::is_control) {
                return None;
            }
            engine::read(utf8)
        })
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_speak(
    ids: *const u32, pitch: *const u32, len: usize, out: *mut ChibiPCM,
) -> i32 {
    unsafe {
        call(out, MAX_PCM, || {
            if ids.is_null() || pitch.is_null() || !ids.is_aligned() || !pitch.is_aligned()
                || !(3..=MAX_TOKENS).contains(&len)
            {
                return None;
            }
            let ids = slice::from_raw_parts(ids, len);
            let stress = slice::from_raw_parts(pitch, len);
            let mut audio = engine::speak(ids, stress)?;
            let mut peak = 0.0f32;
            for &sample in &audio {
                if !sample.is_finite() { return None; }
                peak = peak.max(sample.abs());
            }
            if peak > 0.99 {
                for sample in &mut audio { *sample *= 0.99 / peak; }
            }
            Some(audio)
        })
    }
}

unsafe fn free<T>(buf: Buffer<T>) {
    if !buf.ptr.is_null() {
        drop(unsafe { Box::from_raw(ptr::slice_from_raw_parts_mut(buf.ptr, buf.len)) });
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_free_bytes(buf: ChibiBytes) {
    unsafe { free(buf) };
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn chibi_free_pcm(buf: ChibiPCM) {
    unsafe { free(buf) };
}

#[cfg(feature = "native")]
mod engine {
    use chibi_core::gguf;
    use chibi_tts::model::{Model as Tts, Options};
    use chibi_yomi::{layer1, model::Model as Yomi, words::Words};
    use serde_json::json;
    use std::sync::OnceLock;
    use super::{MAX_PCM, MAX_TOKENS};

    // GGUF float32 views require aligned storage. These assets are verified before compilation.
    #[repr(align(64))]
    struct Aligned<const N: usize>([u8; N]);
    static TTS: Aligned<3_100_096> = Aligned(*include_bytes!(
        concat!(env!("CHIBI_ASSET_DIR"), "/chibi-tts-int4.gguf")
    ));
    static YOMI: Aligned<6_764_960> = Aligned(*include_bytes!(
        concat!(env!("CHIBI_ASSET_DIR"), "/chibi-yomi-int4.gguf")
    ));
    const DICT: &str = include_str!(concat!(env!("CHIBI_ASSET_DIR"), "/words.tsv"));
    const _: () = assert!(DICT.len() == 193_974);

    struct Engine {
        tts: Tts<'static>,
        yomi: Yomi<'static>,
        words: Words,
        voice: usize,
        bos: u32,
        eos: u32,
    }

    fn initialise() -> Option<Engine> {
        let tts = Tts::new(&gguf::read(&TTS.0).ok()?).ok()?;
        let yomi = Yomi::new(&gguf::read(&YOMI.0).ok()?).ok()?;
        let mut words = Words::default();
        if words.load(DICT).ok()? == 0 { return None; }
        let cfg = &tts.config;
        if cfg.sample_rate != 24_000.0 || !(3..=4).contains(&cfg.pitch_values)
            || !(3..=MAX_TOKENS).contains(&cfg.max_tokens) || cfg.symbols.len() > 512
            || cfg.max_frames.checked_mul(cfg.hop)? > MAX_PCM * 4
        {
            return None;
        }
        let voice = cfg.voices.iter().position(|v| v == "yamato")?;
        let bos = cfg.symbols.iter().position(|s| s == "<bos>")? as u32;
        let eos = cfg.symbols.iter().position(|s| s == "<eos>")? as u32;
        Some(Engine { tts, yomi, words, voice, bos, eos })
    }

    fn get() -> Option<&'static Engine> {
        static ENGINE: OnceLock<Option<Engine>> = OnceLock::new();
        ENGINE.get_or_init(initialise).as_ref()
    }

    pub(super) fn catalog() -> Option<Vec<u8>> {
        let cfg = &get()?.tts.config;
        serde_json::to_vec(&json!({
            "symbols": &cfg.symbols, "pitchValues": cfg.pitch_values,
            "maxTokens": cfg.max_tokens, "sampleRate": 24_000,
        })).ok()
    }

    // The caller normalizes NFKC before entering the same upstream Yomi path as the web wrapper.
    pub(super) fn read(text: &str) -> Option<Vec<u8>> {
        let engine = get()?;
        let text = engine.words.substitute(text);
        let read = engine.yomi.read(&text).ok()?;
        let layer = layer1::layer1(&text, &read.tokens, &read.long).ok()?;
        if layer.symbols.len() < 3 || layer.symbols.len() != layer.pitch.len()
            || layer.symbols.len() > MAX_TOKENS || layer.pitch.iter().any(|&v| v > 3)
            || layer.symbols.first().is_none_or(|s| s != "<bos>")
            || layer.symbols.last().is_none_or(|s| s != "<eos>")
        {
            return None;
        }
        serde_json::to_vec(&json!({"symbols":layer.symbols, "pitch":layer.pitch})).ok()
    }

    pub(super) fn speak(ids: &[u32], stress: &[u32]) -> Option<Vec<f32>> {
        let engine = get()?;
        let cfg = &engine.tts.config;
        if ids.len() > cfg.max_tokens || ids.first() != Some(&engine.bos)
            || ids.last() != Some(&engine.eos)
            || ids.iter().any(|&v| (v as usize) >= cfg.symbols.len())
            || stress.iter().any(|&v| (v as usize) >= cfg.pitch_values)
        {
            return None;
        }
        let ids: Vec<usize> = ids.iter().map(|&i| i as usize).collect();
        let stress: Vec<usize> = stress.iter().map(|&i| i as usize).collect();
        let options = Options { voice: engine.voice, speed: 1.0, pitch_shift: 0.0, pitch_range: 1.0, seed: 0 };
        Some(engine.tts.synthesize(&ids, &stress, &options, None, None).ok()?.audio)
    }
}

// Standalone rustc --test / link-only Swift fixture. Never enable in an installable voice.
#[cfg(all(not(feature = "native"), any(test, feature = "fixture")))]
mod engine {
    pub(super) fn catalog() -> Option<Vec<u8>> {
        Some(br#"{"symbols":["<bos>","a","<eos>"],"pitchValues":4,"maxTokens":16,"sampleRate":24000}"#.to_vec())
    }
    pub(super) fn read(text: &str) -> Option<Vec<u8>> {
        (text == "あ。").then(|| br#"{"symbols":["<bos>","a","<eos>"],"pitch":[0,2,0]}"#.to_vec())
    }
    pub(super) fn speak(ids: &[u32], stress: &[u32]) -> Option<Vec<f32>> {
        (ids == [0, 1, 2] && stress == [0, 2, 0]).then(|| vec![0.0, 2.0, -1.0])
    }
}

#[cfg(all(test, not(feature = "native")))]
mod tests {
    use super::*;

    #[test]
    fn fixture_ffi_round_trip_and_clean_failure() {
        unsafe {
            let mut bytes = empty();
            assert_eq!(chibi_catalog(&mut bytes), 1);
            let catalog = std::str::from_utf8(slice::from_raw_parts(bytes.ptr, bytes.len)).unwrap();
            assert!(catalog.contains(r#""sampleRate":24000"#));
            chibi_free_bytes(bytes);
            let mut bytes = empty();
            let text = "あ。";
            assert_eq!(chibi_read(text.as_ptr(), text.len(), &mut bytes), 1);
            assert_eq!(slice::from_raw_parts(bytes.ptr, bytes.len),
                br#"{"symbols":["<bos>","a","<eos>"],"pitch":[0,2,0]}"#);
            chibi_free_bytes(bytes);
            let mut bytes = empty();
            assert_eq!(chibi_read([0xff].as_ptr(), 1, &mut bytes), 0);
            assert!(bytes.ptr.is_null() && bytes.len == 0);
            let mut pcm = empty();
            assert_eq!(chibi_speak([0,1,2].as_ptr(), [0,2,0].as_ptr(), 3, &mut pcm), 1);
            assert_eq!(slice::from_raw_parts(pcm.ptr, pcm.len), &[0.0,0.99,-0.495]);
            chibi_free_pcm(pcm);
            let mut pcm = empty();
            assert_eq!(chibi_speak([0,1,2].as_ptr(), [0,4,0].as_ptr(), 3, &mut pcm), 0);
            assert!(pcm.ptr.is_null() && pcm.len == 0);
            assert_eq!(chibi_read(ptr::null(), MAX_TEXT + 1, &mut bytes), 0);
            assert_eq!(chibi_catalog(ptr::null_mut()), 0);
            chibi_free_bytes(bytes);
            chibi_free_pcm(pcm);
        }
    }
}
