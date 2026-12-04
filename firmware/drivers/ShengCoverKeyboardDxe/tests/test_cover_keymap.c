/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host C99 unit tests for ShengCoverKeymap.h (keymap, modifiers, attach framing, and synthetic MCU parser). */
#define SHENG_HOST_TEST 1
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "ShengCoverKeymap.h"

static void test_keyboard_reports(void) {
    SC_KEY_STATE s;
    SC_KEY_EVENT ev[6];
    SC_U32 n;

    sc_key_reset(&s);

    /* Up arrow press */
    SC_U8 r_up[9] = {0x05, 0x00, 0x00, 0x52, 0, 0, 0, 0, 0};
    n = sc_key_step_report(&s, r_up, SC_TRUE, ev, 6);
    assert(n == 1 && ev[0].ScanCode == SCAN_UP && ev[0].UnicodeChar == 0);

    /* Holding emits no duplicate press; repeat fires at 500ms and 620ms */
    assert(sc_key_step_report(&s, r_up, SC_TRUE, ev, 6) == 0);
    for (int t = 1; t < 50; ++t) {
        assert(!sc_key_tick_repeat(&s, SC_TRUE, &ev[0]));
    }
    assert(sc_key_tick_repeat(&s, SC_TRUE, &ev[0]) && ev[0].ScanCode == SCAN_UP);
    for (int t = 1; t < 12; ++t) {
        assert(!sc_key_tick_repeat(&s, SC_TRUE, &ev[0]));
    }
    assert(sc_key_tick_repeat(&s, SC_TRUE, &ev[0]) && ev[0].ScanCode == SCAN_UP);

    /* ErrorRollOver drops report cleanly without corrupting state */
    SC_U8 r_err[9] = {0x05, 0x00, 0x00, 0x01, 0, 0, 0, 0, 0};
    assert(sc_key_step_report(&s, r_err, SC_TRUE, ev, 6) == 0);

    /* Key release stops repeat */
    SC_U8 r_rel[9] = {0x05, 0x00, 0x00, 0, 0, 0, 0, 0, 0};
    assert(sc_key_step_report(&s, r_rel, SC_TRUE, ev, 6) == 0);
    assert(!sc_key_tick_repeat(&s, SC_TRUE, &ev[0]));

    /* Multi-key roll: Down, Enter, Esc, '3', 'j' */
    SC_U8 r_dn[9] = {0x05, 0x00, 0x00, 0x51, 0x28, 0x29, 0x20, 0x0D, 0};
    n = sc_key_step_report(&s, r_dn, SC_TRUE, ev, 6);
    assert(n == 5);
    assert(ev[0].ScanCode == SCAN_DOWN);
    assert(ev[1].UnicodeChar == CHAR_CARRIAGE_RETURN);
    assert(ev[2].ScanCode == SCAN_ESC);
    assert(ev[3].UnicodeChar == '3');
    assert(ev[4].UnicodeChar == 'j');

    /* Shift + 'a' -> 'A', plus '0' and space */
    sc_key_reset(&s);
    SC_U8 r_shift[9] = {0x05, 0x02, 0x00, 0x04, 0x27, 0x2C, 0, 0, 0};
    n = sc_key_step_report(&s, r_shift, SC_TRUE, ev, 6);
    assert(n == 3 && ev[0].UnicodeChar == 'A' && ev[1].UnicodeChar == '0' && ev[2].UnicodeChar == ' ');

    /* Hall lid/tablet gating suppresses key input when disabled */
    sc_key_reset(&s);
    assert(sc_key_step_report(&s, r_up, SC_FALSE, ev, 6) == 0);
}

static void test_frames_and_control(void) {
    SC_WN8030_FRAME f;
    SC_U8 r_up[9] = {0x05, 0x00, 0x00, 0x52, 0, 0, 0, 0, 0};
    SC_U8 kframe[WN8030_FRAME_BYTES];
    memset(kframe, 0, sizeof(kframe));
    kframe[0] = 0x57;
    kframe[2] = 0x01;
    memcpy(kframe + 3, r_up, 9);
    assert(sc_wn8030_parse(kframe, &f) == SC_FRAME_KEYBOARD && f.Report[3] == 0x52);

    SC_U8 aframe[WN8030_FRAME_BYTES];
    memset(aframe, 0, sizeof(aframe));
    aframe[0] = 0x57;
    aframe[2] = 0x01;
    aframe[3] = 0x23;
    aframe[5] = 0x38;
    aframe[6] = 0x80;
    aframe[7] = 0xA2;
    aframe[12] = 0x03;
    assert(sc_wn8030_parse(aframe, &f) == SC_FRAME_ATTACH && f.Attached == 1);
    aframe[12] = 0x00;
    assert(sc_wn8030_parse(aframe, &f) == SC_FRAME_ATTACH && f.Attached == 0);

    SC_U8 cmd[1 + WN8030_COMMAND_BYTES];
    SC_U8 one = 1;
    SC_U32 cmd_len = sc_wn8030_control(cmd, WN8030_CMD_KEYBOARD_POWER, &one, 1);
    assert(cmd_len == 67 && cmd[0] == 0x5C && cmd[1] == 0x32 && cmd[7] == 0x25 && cmd[9] == 0x01);
    assert(cmd[10] == sc_sum8(cmd + 3, 7));
}

static void test_synthetic_mcu_image(void) {
    /* Synthetic MCU container matching WN8030 header + checksum contract without redistributing firmware. */
    SC_U32 img_size = WN8030_IMAGE_MIN + 1024u;
    SC_U32 code_size = 1024u;
    SC_U8 *img = calloc(1, img_size);
    assert(img != NULL);

    static const char magic[7] = {'N', 'A', 'N', 'O', ' ', 'I', 'C'};
    memcpy(img + WN8030_IMAGE_HEADER, magic, sizeof(magic));
    SC_U32 sum = 0;
    for (SC_U32 i = 0; i < code_size; ++i) {
        SC_U8 b = (SC_U8)((i * 37u + 11u) & 0xFFu);
        img[WN8030_IMAGE_CODE + i] = b;
        sum += b;
    }
    sc_put_le32(img + WN8030_IMAGE_HEADER + 48u, code_size);
    sc_put_le32(img + WN8030_IMAGE_HEADER + 52u, sum);

    SC_U32 parsed_code = 0;
    assert(sc_wn8030_image_check(img, img_size, &parsed_code) == 0);
    assert(parsed_code == code_size);

    SC_U8 hdr_cmd[1 + WN8030_HEADER_COMMAND_BYTES];
    SC_U32 hlen = sc_wn8030_header_command(hdr_cmd, img, parsed_code);
    assert(hlen == 1u + WN8030_HEADER_COMMAND_BYTES);
    assert(hdr_cmd[0] == WN8030_REG_WRITE && hdr_cmd[1] == 0x06u);

    SC_U8 data_cmd[1 + WN8030_DATA_COMMAND_BYTES];
    SC_U32 next = 0;
    SC_U32 chunks = 0;
    for (SC_U32 off = 0; off < parsed_code; off = next) {
        SC_U32 dlen = sc_wn8030_data_command(data_cmd, img, parsed_code, off, &next);
        assert(dlen == 1u + WN8030_DATA_COMMAND_BYTES);
        chunks++;
    }
    assert(chunks == 3u && next == parsed_code);

    /* Corrupting payload invalidates checksum */
    img[WN8030_IMAGE_CODE + 5] ^= 0x01u;
    assert(sc_wn8030_image_check(img, img_size, &parsed_code) == -4);

    free(img);
}

int main(void) {
    test_keyboard_reports();
    test_frames_and_control();
    test_synthetic_mcu_image();
    printf("PASS: ShengCoverKeymap host unit tests\n");
    return 0;
}
