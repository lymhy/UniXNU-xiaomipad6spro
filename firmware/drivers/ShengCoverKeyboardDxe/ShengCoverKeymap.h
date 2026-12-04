/** @file
  Nanosic WN8030 codec + HID boot-keyboard usage translator for sheng UEFI.
  Pure C helpers compatible with both EDK2 CLANGPDB and host gcc unit tests.

  SPDX-License-Identifier: BSD-2-Clause-Patent
**/
#ifndef SHENG_COVER_KEYMAP_H
#define SHENG_COVER_KEYMAP_H

#ifdef SHENG_HOST_TEST
#include <stddef.h>
#include <stdint.h>
#define SC_U8   uint8_t
#define SC_U16  uint16_t
#define SC_U32  uint32_t
#define SC_U64  uint64_t
#define SC_I16  int16_t
#define SC_I32  int32_t
#define SC_BOOL int
#define SC_TRUE 1
#define SC_FALSE 0

#ifndef SCAN_NULL
#define SCAN_NULL       0x0000u
#define SCAN_UP         0x0001u
#define SCAN_DOWN       0x0002u
#define SCAN_RIGHT      0x0003u
#define SCAN_LEFT       0x0004u
#define SCAN_HOME       0x0005u
#define SCAN_END        0x0006u
#define SCAN_PAGE_UP    0x0009u
#define SCAN_PAGE_DOWN  0x000Au
#define SCAN_ESC        0x0017u
#define CHAR_BACKSPACE        0x0008u
#define CHAR_TAB              0x0009u
#define CHAR_LINEFEED         0x000Au
#define CHAR_CARRIAGE_RETURN  0x000Du
#endif
#else
#include <Uefi.h>
#define SC_U8   UINT8
#define SC_U16  UINT16
#define SC_U32  UINT32
#define SC_U64  UINT64
#define SC_I16  INT16
#define SC_I32  INT32
#define SC_BOOL BOOLEAN
#define SC_TRUE TRUE
#define SC_FALSE FALSE
#endif

#define WN8030_ADDRESS               0x4Cu
#define WN8030_REG_WRITE             0x5Cu
#define WN8030_REG_READ              0x4Cu
#define WN8030_FRAME_BYTES           68u
#define WN8030_COMMAND_BYTES         66u
#define WN8030_BOOT_ID               0xC8u
#define WN8030_ROM_ID                0x04u
#define WN8030_ROM_STATE             0x05u
#define WN8030_ROM_VERIFY            0x08u
#define WN8030_ROM_BOOT              0x09u
#define WN8030_ROM_IDLE              0u
#define WN8030_ROM_HEADER            1u
#define WN8030_ROM_VERIFIED          3u

#define WN8030_IMAGE_HEADER          0x7FC0u
#define WN8030_IMAGE_CODE            0x8000u
#define WN8030_IMAGE_MIN             0xA000u
#define WN8030_HEADER_COMMAND_BYTES  65u
#define WN8030_DATA_COMMAND_BYTES    512u
#define WN8030_DATA_CHUNK            503u

#define WN8030_CMD_TOUCHPAD          0x21u
#define WN8030_CMD_BACKLIGHT         0x23u
#define WN8030_CMD_KEYBOARD_POWER    0x25u
#define WN8030_CMD_INDICATOR         0x2Eu

#define WN8030_KEYBOARD_REPORT       9u
#define WN8030_KEYBOARD_ID           0x05u
#define WN8030_CONSUMER_ID           0x06u
#define WN8030_TOUCHPAD_ID           0x19u

#define SC_REPEAT_DELAY_TICKS        50u   /* 500 ms at 10 ms/tick */
#define SC_REPEAT_PERIOD_TICKS       12u   /* 120 ms between repeats */

enum {
  SC_FRAME_INVALID = 0,
  SC_FRAME_KEYBOARD,
  SC_FRAME_CONSUMER,
  SC_FRAME_TOUCHPAD,
  SC_FRAME_ATTACH,
  SC_FRAME_OTHER
};

typedef struct {
  int          Kind;
  const SC_U8  *Report;
  SC_U32       Length;
  int          Attached;
} SC_WN8030_FRAME;

typedef struct {
  SC_U16  ScanCode;
  SC_U16  UnicodeChar;
} SC_KEY_EVENT;

typedef struct {
  SC_U8   Held[6];
  SC_U8   Mods;
  SC_U8   RepeatUsage;
  SC_U16  RepeatTicks;
} SC_KEY_STATE;

static inline SC_U16 sc_le16 (const SC_U8 *p) {
  return (SC_U16)p[0] | ((SC_U16)p[1] << 8);
}

static inline SC_U32 sc_le32 (const SC_U8 *p) {
  return (SC_U32)sc_le16 (p) | ((SC_U32)sc_le16 (p + 2) << 16);
}

static inline void sc_put_le16 (SC_U8 *p, SC_U32 v) {
  p[0] = (SC_U8)v;
  p[1] = (SC_U8)(v >> 8);
}

static inline void sc_put_le32 (SC_U8 *p, SC_U32 v) {
  sc_put_le16 (p, v);
  sc_put_le16 (p + 2, v >> 16);
}

static inline void sc_put_be32 (SC_U8 *p, SC_U32 v) {
  p[0] = (SC_U8)(v >> 24);
  p[1] = (SC_U8)(v >> 16);
  p[2] = (SC_U8)(v >> 8);
  p[3] = (SC_U8)v;
}

static inline void sc_zero (SC_U8 *p, SC_U32 n) {
  SC_U32 i;
  for (i = 0; i < n; ++i) {
    p[i] = 0;
  }
}

static inline SC_U8 sc_sum8 (const SC_U8 *bytes, SC_U32 length) {
  SC_U8  sum = 0;
  SC_U32 i;
  for (i = 0; i < length; ++i) {
    sum = (SC_U8)(sum + bytes[i]);
  }
  return sum;
}

static inline SC_U32 sc_sum32 (const SC_U8 *bytes, SC_U32 length) {
  SC_U32 sum = 0;
  SC_U32 i;
  for (i = 0; i < length; i += 4u) {
    SC_U32 word = 0;
    SC_U32 k;
    for (k = 0; k < 4u && (i + k) < length; ++k) {
      word |= (SC_U32)bytes[i + k] << (8u * k);
    }
    sum += word;
  }
  return sum;
}

static inline SC_U32 sc_wn8030_control (
  SC_U8        out[1 + WN8030_COMMAND_BYTES],
  SC_U8        command,
  const SC_U8  *payload,
  SC_U8        length
  )
{
  SC_U8  *f = out + 1;
  SC_U32 i;

  if ((length > WN8030_COMMAND_BYTES - 9u) || (length && !payload)) {
    return 0;
  }
  out[0] = WN8030_REG_WRITE;
  sc_zero (f, WN8030_COMMAND_BYTES);
  f[0] = 0x32u;
  f[2] = 0x4Eu;
  f[3] = 0x31u;
  f[4] = 0x80u;
  f[5] = 0x38u;
  f[6] = command;
  f[7] = length;
  for (i = 0; i < length; ++i) {
    f[8u + i] = payload[i];
  }
  f[8u + length] = sc_sum8 (f + 2, 6u + length);
  return 1u + WN8030_COMMAND_BYTES;
}

static inline int sc_wn8030_image_check (
  const SC_U8  *image,
  SC_U32       size,
  SC_U32       *code_size
  )
{
  static const char magic[7] = {'N', 'A', 'N', 'O', ' ', 'I', 'C'};
  const SC_U8       *h;
  SC_U32            code;
  SC_U32            sum = 0;
  SC_U32            i;

  if (!image || (size < WN8030_IMAGE_MIN)) {
    return -1;
  }
  h = image + WN8030_IMAGE_HEADER;
  for (i = 0; i < sizeof (magic); ++i) {
    if (h[i] != (SC_U8)magic[i]) {
      return -2;
    }
  }
  code = sc_le32 (h + 48);
  if (!code || (code > size - WN8030_IMAGE_CODE)) {
    return -3;
  }
  for (i = 0; i < code; ++i) {
    sum += image[WN8030_IMAGE_CODE + i];
  }
  if (sum != sc_le32 (h + 52)) {
    return -4;
  }
  if (code_size) {
    *code_size = code;
  }
  return 0;
}

static inline SC_U32 sc_wn8030_header_command (
  SC_U8        out[1 + WN8030_HEADER_COMMAND_BYTES],
  const SC_U8  *image,
  SC_U32       code_size
  )
{
  const SC_U8  *h = image + WN8030_IMAGE_HEADER;
  SC_U8        *c = out + 1;
  SC_U32       i;

  out[0] = WN8030_REG_WRITE;
  sc_zero (c, WN8030_HEADER_COMMAND_BYTES);
  c[0] = 0x06u;
  for (i = 0; i < 7u; ++i) {
    c[1u + i] = h[i];
  }
  sc_put_le16 (c + 8, 0x8140u);
  sc_put_le32 (c + 10, 0x2345u);
  sc_put_le32 (c + 14, 0x40u);
  sc_put_le32 (c + 18, code_size);
  for (i = 0; i < 4u; ++i) {
    c[22u + i] = h[21u + i];
  }
  for (i = 0; i < 4u; ++i) {
    c[26u + i] = h[25u + i];
  }
  c[30] = h[29];
  c[31] = h[30];
  sc_put_le32 (c + 53, sc_sum32 (image + WN8030_IMAGE_CODE, code_size));
  c[64] = sc_sum8 (c + 1, 63u);
  return 1u + WN8030_HEADER_COMMAND_BYTES;
}

static inline SC_U32 sc_wn8030_data_command (
  SC_U8        out[1 + WN8030_DATA_COMMAND_BYTES],
  const SC_U8  *image,
  SC_U32       code_size,
  SC_U32       offset,
  SC_U32       *next
  )
{
  SC_U32  n;
  SC_U8   *c = out + 1;
  SC_U32  i;

  if (offset >= code_size) {
    return 0;
  }
  n = (code_size - offset < WN8030_DATA_CHUNK) ? (code_size - offset) : WN8030_DATA_CHUNK;
  out[0] = WN8030_REG_WRITE;
  sc_zero (c, WN8030_DATA_COMMAND_BYTES);
  c[0] = 0x07u;
  sc_put_be32 (c + 1, offset);
  sc_put_be32 (c + 5, n);
  for (i = 0; i < n; ++i) {
    c[9u + i] = image[WN8030_IMAGE_CODE + offset + i];
  }
  if (next) {
    *next = offset + n;
  }
  return 1u + WN8030_DATA_COMMAND_BYTES;
}

static inline int sc_wn8030_parse (
  const SC_U8      frame[WN8030_FRAME_BYTES],
  SC_WN8030_FRAME  *out
  )
{
  sc_zero ((SC_U8 *)out, (SC_U32)sizeof (*out));
  out->Attached = -1;
  if ((frame[0] != 0x57u) || !frame[2]) {
    out->Kind = SC_FRAME_INVALID;
    return out->Kind;
  }

  out->Report = frame + 3;
  switch (frame[3]) {
    case WN8030_KEYBOARD_ID:
      out->Length = WN8030_KEYBOARD_REPORT;
      out->Kind   = SC_FRAME_KEYBOARD;
      return out->Kind;
    case WN8030_CONSUMER_ID:
      out->Length = 3u;
      out->Kind   = SC_FRAME_CONSUMER;
      return out->Kind;
    case WN8030_TOUCHPAD_ID:
      out->Length = 21u;
      out->Kind   = SC_FRAME_TOUCHPAD;
      return out->Kind;
    case 0x22u:
    case 0x23u:
    case 0x24u:
      break;
    default:
      out->Report = 0;
      out->Kind   = SC_FRAME_OTHER;
      return out->Kind;
  }

  out->Report = 0;
  if ((frame[5] != 0x38u) || (frame[6] != 0x80u)) {
    out->Kind = SC_FRAME_OTHER;
    return out->Kind;
  }

  if (frame[7] == 0xA2u) {
    SC_U8 st = frame[12] & 3u;
    out->Attached = (st == 3u) ? 1 : (st == 0u) ? 0 : -1;
    out->Kind     = SC_FRAME_ATTACH;
    return out->Kind;
  }

  out->Kind = SC_FRAME_OTHER;
  return out->Kind;
}

static inline SC_BOOL sc_translate_usage (
  SC_U8         usage,
  SC_U8         mods,
  SC_KEY_EVENT  *ev
  )
{
  SC_BOOL shift = ((mods & 0x22u) != 0u) ? SC_TRUE : SC_FALSE;

  ev->ScanCode    = SCAN_NULL;
  ev->UnicodeChar = 0;

  if ((usage >= 0x04u) && (usage <= 0x1Du)) {
    ev->UnicodeChar = (SC_U16)((shift ? 'A' : 'a') + (usage - 0x04u));
    return SC_TRUE;
  }
  if ((usage >= 0x1Eu) && (usage <= 0x26u)) {
    ev->UnicodeChar = (SC_U16)('1' + (usage - 0x1Eu));
    return SC_TRUE;
  }
  if (usage == 0x27u) {
    ev->UnicodeChar = '0';
    return SC_TRUE;
  }
  if ((usage >= 0x59u) && (usage <= 0x61u)) {
    ev->UnicodeChar = (SC_U16)('1' + (usage - 0x59u));
    return SC_TRUE;
  }
  if (usage == 0x62u) {
    ev->UnicodeChar = '0';
    return SC_TRUE;
  }

  switch (usage) {
    case 0x28u:
    case 0x58u:
      ev->UnicodeChar = CHAR_CARRIAGE_RETURN;
      return SC_TRUE;
    case 0x29u:
      ev->ScanCode = SCAN_ESC;
      return SC_TRUE;
    case 0x2Au:
      ev->UnicodeChar = CHAR_BACKSPACE;
      return SC_TRUE;
    case 0x2Bu:
      ev->UnicodeChar = CHAR_TAB;
      return SC_TRUE;
    case 0x2Cu:
      ev->UnicodeChar = ' ';
      return SC_TRUE;
    case 0x4Au:
      ev->ScanCode = SCAN_HOME;
      return SC_TRUE;
    case 0x4Bu:
      ev->ScanCode = SCAN_PAGE_UP;
      return SC_TRUE;
    case 0x4Du:
      ev->ScanCode = SCAN_END;
      return SC_TRUE;
    case 0x4Eu:
      ev->ScanCode = SCAN_PAGE_DOWN;
      return SC_TRUE;
    case 0x4Fu:
      ev->ScanCode = SCAN_RIGHT;
      return SC_TRUE;
    case 0x50u:
      ev->ScanCode = SCAN_LEFT;
      return SC_TRUE;
    case 0x51u:
      ev->ScanCode = SCAN_DOWN;
      return SC_TRUE;
    case 0x52u:
      ev->ScanCode = SCAN_UP;
      return SC_TRUE;
    default:
      return SC_FALSE;
  }
}

static inline void sc_key_reset (SC_KEY_STATE *s) {
  SC_U32 i;
  for (i = 0; i < 6u; ++i) {
    s->Held[i] = 0;
  }
  s->Mods        = 0;
  s->RepeatUsage = 0;
  s->RepeatTicks = 0;
}

static inline SC_U32 sc_key_step_report (
  SC_KEY_STATE  *s,
  const SC_U8   report[WN8030_KEYBOARD_REPORT],
  SC_BOOL       input_enabled,
  SC_KEY_EVENT  *out,
  SC_U32        max_out
  )
{
  SC_U32 i;
  SC_U32 j;
  SC_U32 out_count = 0;
  SC_U8  mods;
  SC_BOOL repeat_still_held = SC_FALSE;

  if (!report || (report[0] != WN8030_KEYBOARD_ID)) {
    return 0;
  }

  for (i = 0; i < 6u; ++i) {
    SC_U8 u = report[3u + i];
    if ((u >= 1u) && (u <= 3u)) {
      return 0;
    }
  }

  mods = report[1];
  for (i = 0; i < 6u; ++i) {
    SC_U8   u = report[3u + i];
    SC_BOOL already = SC_FALSE;

    if (u <= 3u) {
      continue;
    }
    if (u == s->RepeatUsage) {
      repeat_still_held = SC_TRUE;
    }
    for (j = 0; j < 6u; ++j) {
      if (s->Held[j] == u) {
        already = SC_TRUE;
        break;
      }
    }
    if (!already && input_enabled) {
      SC_KEY_EVENT ev;
      if (sc_translate_usage (u, mods, &ev) && (out_count < max_out)) {
        out[out_count++] = ev;
      }
      if ((u == 0x51u) || (u == 0x52u)) {
        s->RepeatUsage    = u;
        s->RepeatTicks    = 0;
        repeat_still_held = SC_TRUE;
      }
    }
  }

  if (!repeat_still_held || !input_enabled) {
    s->RepeatUsage = 0;
    s->RepeatTicks = 0;
  }

  for (i = 0; i < 6u; ++i) {
    s->Held[i] = input_enabled ? report[3u + i] : 0u;
  }
  s->Mods = input_enabled ? mods : 0u;
  return out_count;
}

static inline SC_BOOL sc_key_tick_repeat (
  SC_KEY_STATE  *s,
  SC_BOOL       input_enabled,
  SC_KEY_EVENT  *out
  )
{
  if (!input_enabled || ((s->RepeatUsage != 0x51u) && (s->RepeatUsage != 0x52u))) {
    s->RepeatUsage = 0;
    s->RepeatTicks = 0;
    return SC_FALSE;
  }

  ++s->RepeatTicks;
  if (s->RepeatTicks >= SC_REPEAT_DELAY_TICKS) {
    SC_U16 rel = (SC_U16)(s->RepeatTicks - SC_REPEAT_DELAY_TICKS);
    if ((rel % SC_REPEAT_PERIOD_TICKS) == 0u) {
      return sc_translate_usage (s->RepeatUsage, s->Mods, out);
    }
  }
  return SC_FALSE;
}

#endif
