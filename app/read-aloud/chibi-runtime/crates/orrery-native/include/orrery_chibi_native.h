#ifndef ORRERY_CHIBI_NATIVE_H
#define ORRERY_CHIBI_NATIVE_H

#include <stddef.h>
#include <stdint.h>

#if defined(__clang__)
#define OC_NULLABLE _Nullable
#define OC_NONNULL _Nonnull
#else
#define OC_NULLABLE
#define OC_NONNULL
#endif

typedef struct { uint8_t *OC_NULLABLE ptr; size_t len; } ChibiBytes;
typedef struct { float *OC_NULLABLE ptr; size_t len; } ChibiPCM;

/* All calls are synchronous. Use a serial voice worker, not an audio callback.
 * Pass fresh out storage, valid nonoverlapping buffers, exact lengths and NFKC UTF-8.
 * Return 1 on success, or 0 with a null/zero out on supported refusal.
 * JSON is length-delimited UTF-8 (not NUL-terminated); PCM is mono float32 at 24000 Hz.
 * Only use these library frees, exactly once per owned result. Do not reconstruct buffers.
 */
int32_t chibi_catalog(ChibiBytes *OC_NONNULL out);
int32_t chibi_read(const uint8_t *OC_NONNULL text, size_t len, ChibiBytes *OC_NONNULL out);
int32_t chibi_speak(const uint32_t *OC_NONNULL ids, const uint32_t *OC_NONNULL pitch,
                    size_t len, ChibiPCM *OC_NONNULL out);
void chibi_free_bytes(ChibiBytes result);
void chibi_free_pcm(ChibiPCM result);

#undef OC_NULLABLE
#undef OC_NONNULL
#endif
