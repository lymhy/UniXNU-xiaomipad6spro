/** @file
  SPDX-License-Identifier: BSD-2-Clause-Patent

  Nanosic WN8030 magnetic keyboard cover SimpleTextIn DXE driver for Xiaomi Pad 6S Pro (sheng).

  Drives WN8030 on I2C9 (QUP2 SE1 0x00884000, client 0x4c) using polled GENI I2C at 1000 kHz,
  loads \\EFI\\UniXNU\\MCU_Upgrade.bin when the ESP volume mounts, exposes key presses via
  EFI_SIMPLE_TEXT_INPUT_PROTOCOL registered in ConIn, and quiesces hardware on ExitBootServices.
**/

#include <Uefi.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DebugLib.h>
#include <Library/DevicePathLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiDriverEntryPoint.h>
#include <Library/UefiLib.h>
#include <Library/UefiRuntimeServicesTableLib.h>
#include <Protocol/DevicePath.h>
#include <Protocol/SimpleFileSystem.h>
#include <Protocol/SimpleTextIn.h>
#include <Guid/EventGroup.h>
#include <Guid/FileInfo.h>
#include <Guid/GlobalVariable.h>

#include "ShengCoverKeymap.h"

/* Hardware bases (all pre-mapped in MemoryMapLib.c as NS_DEVICE / UNCACHED_UNBUFFERED_XN). */
#define GCC_BASE           0x00100000ULL
#define QUP2_SE1_BASE      0x00884000ULL
#define TLMM_BASE          0x0F100000ULL
#define RPMH_RSC_BASE      0x17A20000ULL
#define CMD_DB_BASE        0x81C60000ULL
#define CMD_DB_SIZE        0x00020000U

/* GCC registers */
#define GCC_GPLL0_MODE     0x00000U
#define GCC_QUP2_VOTE      0x52010U
#define GCC_GPLL0_ENABLE   0x52018U
#define GCC_QUP2_VOTE_BITS ((1U << 0) | (1U << 1) | (1U << 2) | (1U << 3) | (1U << 5))
#define GCC_QUP2_S1_RCG    0x1E148U
#define CBCR_CLK_OFF       (1U << 31)

/* TLMM GPIO numbers & offsets */
#define PIN_STATUS         56U
#define PIN_SLEEP          57U
#define PIN_RESET          58U
#define PIN_SDA            60U
#define PIN_SCL            61U
#define PIN_IRQ            62U
#define PIN_LID            171U
#define PIN_TABLET         172U

#define TLMM_CTL           0x0U
#define TLMM_IO            0x4U
#define TLMM_INTR_CFG      0x8U
#define TLMM_INTR_STATUS   0xCU

/* RPMh / cmd-db constants */
#define CMD_DB_MAGIC       0x0C0330DBU
#define RSC_TCS_OFFSET     0xD00U
#define RPMH_TCS_INDEX     2U

/* GENI I2C registers */
#define GENI_CLK_CFG         0x048U
#define GENI_IF_DISABLE      0x064U
#define GENI_FW_REVISION     0x068U
#define GENI_BYTE_GRAN       0x254U
#define GENI_DMA_MODE        0x258U
#define GENI_TX_PACK0        0x260U
#define GENI_TX_PACK1        0x264U
#define GENI_TX_LEN          0x26CU
#define GENI_RX_LEN          0x270U
#define GENI_SCL_COUNTERS    0x278U
#define GENI_RX_PACK0        0x284U
#define GENI_RX_PACK1        0x288U
#define GENI_M_CMD0          0x600U
#define GENI_M_CMD_CTRL      0x604U
#define GENI_M_IRQ_STATUS    0x610U
#define GENI_M_IRQ_EN        0x614U
#define GENI_M_IRQ_CLEAR     0x618U
#define GENI_TX_FIFO         0x700U
#define GENI_RX_FIFO         0x780U
#define GENI_TX_FIFO_STATUS  0x800U
#define GENI_RX_FIFO_STATUS  0x804U
#define GENI_TX_WATERMARK    0x80CU
#define GENI_RX_WATERMARK    0x810U
#define GENI_RX_RFR_WM       0x814U
#define GENI_SE_IRQ_EN       0xE1CU
#define GENI_HW_PARAM_0      0xE24U
#define GENI_HW_PARAM_1      0xE28U

#define GENI_M_CMD_DONE      (1U << 0)
#define GENI_M_CMD_OVERRUN   (1U << 1)
#define GENI_M_ILLEGAL_CMD   (1U << 2)
#define GENI_M_CMD_FAILURE   (1U << 3)
#define GENI_M_CMD_CANCEL    (1U << 4)
#define GENI_M_CMD_ABORT     (1U << 5)
#define GENI_M_GP_IRQ        (0x3FU << 9)
#define GENI_M_RX_WATERMARK  (1U << 26)
#define GENI_M_RX_LAST       (1U << 27)
#define GENI_M_TX_WATERMARK  (1U << 30)
#define GENI_M_ERRORS        (GENI_M_CMD_OVERRUN | GENI_M_ILLEGAL_CMD | GENI_M_CMD_FAILURE | GENI_M_GP_IRQ)
#define GENI_M_IRQ_WANTED    (GENI_M_CMD_DONE | GENI_M_ERRORS | GENI_M_CMD_CANCEL | GENI_M_CMD_ABORT | GENI_M_TX_WATERMARK)
#define GENI_SE_M_IRQ_EN     (1U << 2)
#define GENI_CMD_CTRL_ABORT  (1U << 1)
#define GENI_CMD_CTRL_CANCEL (1U << 2)
#define GENI_PROTO_I2C       3U
#define GENI_OP_WRITE        1U
#define GENI_OP_READ         2U
#define GENI_STOP_STRETCH    (1U << 2)

#define POLL_INTERVAL_MS     10U
#define KEEPALIVE_TICKS      1000U   /* 10 s */
#define INSURANCE_TICKS      25U     /* 250 ms fallback read even without IRQ edge */
#define DRAIN_BUDGET         8U
#define MAX_CONSEC_ERRORS    10U
#define QUEUE_SIZE           32U

typedef struct {
  VENDOR_DEVICE_PATH        Vendor;
  EFI_DEVICE_PATH_PROTOCOL  End;
} SHENG_COVER_DEVICE_PATH;

STATIC SHENG_COVER_DEVICE_PATH  mPath = {
  {
    { HARDWARE_DEVICE_PATH, HW_VENDOR_DP, { sizeof (VENDOR_DEVICE_PATH), 0 } },
    { 0xA3C49F12, 0x8E71, 0x4D0B, { 0x91, 0x52, 0x7E, 0x3A, 0x6B, 0x04, 0xC8, 0x19 } }
  },
  { END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, { sizeof (EFI_DEVICE_PATH_PROTOCOL), 0 } }
};

enum { GENI_IDLE = 0, GENI_TX_WAIT, GENI_WRITE_DONE, GENI_READ_DONE, GENI_CANCELLING, GENI_ABORTING };
enum { GENI_PENDING = 0, GENI_DONE = 1, GENI_FAILED = 2 };

typedef struct {
  UINT8        Phase;
  UINT8        Reading;
  UINT8        TxWords;
  UINT8        RxLength;
  UINT8        Data;
  UINT32       Tx[2];
  UINT32       Length;
  CONST UINT8  *TxBuffer;
  UINT8        *RxBuffer;
  UINT32       TxDone;
  UINT32       RxDone;
  UINT32       RxTotal;
  UINT32       TxFifoWords;
  UINT32       RxFifoWords;
} GENI_I2C_STATE;

STATIC EFI_HANDLE    mHandle;
STATIC EFI_EVENT     mTimer;
STATIC EFI_EVENT     mFsEvent;
STATIC VOID          *mFsRegistration;
STATIC EFI_EVENT     mExitEvent;

STATIC EFI_INPUT_KEY  mQueue[QUEUE_SIZE];
STATIC UINTN          mHead;
STATIC UINTN          mCount;

STATIC GENI_I2C_STATE  mBus;
STATIC SC_KEY_STATE    mKeyState;
STATIC BOOLEAN         mStarted;
STATIC BOOLEAN         mInitFailed;
STATIC BOOLEAN         mExited;
STATIC BOOLEAN         mAttached;
STATIC BOOLEAN         mInputEnabled = TRUE;
STATIC BOOLEAN         mIrqWasLow    = TRUE;
STATIC UINTN           mConsecErrors;
STATIC UINTN           mTickCounter;
STATIC UINTN           mKeepaliveCounter;
STATIC UINTN           mInsuranceCounter;

STATIC UINT32 Rd32 (UINTN Addr) {
  return *(volatile UINT32 *)Addr;
}

STATIC VOID Wr32 (UINTN Addr, UINT32 Val) {
  *(volatile UINT32 *)Addr = Val;
  MemoryFence ();
}

STATIC UINTN PinAddr (UINT32 Pin) {
  return (UINTN)TLMM_BASE + (UINTN)Pin * 0x1000U;
}

STATIC VOID PinSetOut (UINT32 Pin, BOOLEAN High) {
  Wr32 (PinAddr (Pin) + TLMM_IO, High ? 2U : 0U);
}

STATIC BOOLEAN PinLevel (UINT32 Pin) {
  return (Rd32 (PinAddr (Pin) + TLMM_IO) & 1U) != 0U;
}

/* ---------------------------------------------------------------------------
 * Console queue + SimpleTextIn protocol
 * --------------------------------------------------------------------------- */

STATIC
EFI_STATUS
EFIAPI
KeyReset (
  IN EFI_SIMPLE_TEXT_INPUT_PROTOCOL  *This,
  IN BOOLEAN                         ExtendedVerification
  )
{
  EFI_TPL  Tpl = gBS->RaiseTPL (TPL_NOTIFY);

  (VOID)This;
  (VOID)ExtendedVerification;
  mHead  = 0;
  mCount = 0;
  sc_key_reset (&mKeyState);
  gBS->RestoreTPL (Tpl);
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
KeyRead (
  IN  EFI_SIMPLE_TEXT_INPUT_PROTOCOL  *This,
  OUT EFI_INPUT_KEY                   *Key
  )
{
  EFI_TPL  Tpl;

  (VOID)This;
  if (Key == NULL) {
    return EFI_INVALID_PARAMETER;
  }

  Tpl = gBS->RaiseTPL (TPL_NOTIFY);
  if (mCount == 0) {
    gBS->RestoreTPL (Tpl);
    return EFI_NOT_READY;
  }

  *Key  = mQueue[mHead];
  mHead = (mHead + 1U) % QUEUE_SIZE;
  mCount--;
  gBS->RestoreTPL (Tpl);
  return EFI_SUCCESS;
}

STATIC EFI_SIMPLE_TEXT_INPUT_PROTOCOL  mInput = { KeyReset, KeyRead, NULL };

STATIC
VOID
EFIAPI
KeyWait (
  IN EFI_EVENT  Event,
  IN VOID       *Context
  )
{
  (VOID)Context;
  if (mCount != 0) {
    gBS->SignalEvent (Event);
  }
}

STATIC
VOID
PushKey (
  IN UINT16  Scan,
  IN CHAR16  Unicode
  )
{
  EFI_TPL  Tpl = gBS->RaiseTPL (TPL_NOTIFY);

  if (mCount < QUEUE_SIZE) {
    UINTN  Idx = (mHead + mCount) % QUEUE_SIZE;
    mQueue[Idx].ScanCode    = Scan;
    mQueue[Idx].UnicodeChar = Unicode;
    mCount++;
    gBS->SignalEvent (mInput.WaitForKey);
  }

  gBS->RestoreTPL (Tpl);
}

/* ---------------------------------------------------------------------------
 * Polled GENI I2C on QUP2 SE1
 * --------------------------------------------------------------------------- */

STATIC UINT32 FifoWords (UINT32 Param) {
  UINT32  W = (Param >> 16) & 0x3FU;
  return (W != 0U) ? W : 16U;
}

STATIC VOID GeniFeed (VOID) {
  UINT32  Used = Rd32 ((UINTN)QUP2_SE1_BASE + GENI_TX_FIFO_STATUS) & 0x0FFFFFFFU;
  UINT32  Room = (Used < mBus.TxFifoWords) ? (mBus.TxFifoWords - Used) : 0U;

  while ((Room > 0U) && (mBus.TxDone < mBus.Length)) {
    UINT32  Word = 0;
    UINT32  K;
    for (K = 0; (K < 4U) && (mBus.TxDone < mBus.Length); ++K) {
      Word |= (UINT32)mBus.TxBuffer[mBus.TxDone++] << (8U * K);
    }
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_FIFO, Word);
    Room--;
  }

  if (mBus.TxDone == mBus.Length) {
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 0U);
    mBus.Phase = GENI_WRITE_DONE;
  }
}

STATIC VOID GeniDrain (VOID) {
  UINT32  Words = Rd32 ((UINTN)QUP2_SE1_BASE + GENI_RX_FIFO_STATUS) & 0x01FFFFFFU;

  while (Words > 0U) {
    UINT32  Word = Rd32 ((UINTN)QUP2_SE1_BASE + GENI_RX_FIFO);
    UINT32  K;
    for (K = 0; (K < 4U) && (mBus.RxBuffer != NULL) && (mBus.RxDone < mBus.RxTotal); ++K) {
      mBus.RxBuffer[mBus.RxDone++] = (UINT8)(Word >> (8U * K));
    }
    Words--;
  }
}

STATIC INT32 GeniFinish (BOOLEAN Ok) {
  mBus.Phase = GENI_IDLE;
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 0U);
  if (mBus.RxBuffer != NULL) {
    if (!Ok) {
      UINT8  *Keep = mBus.RxBuffer;
      mBus.RxBuffer = NULL;
      GeniDrain ();
      mBus.RxBuffer = Keep;
    }
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_EN, GENI_M_IRQ_WANTED);
  }
  mBus.TxBuffer = NULL;
  mBus.RxBuffer = NULL;
  return Ok ? GENI_DONE : GENI_FAILED;
}

STATIC INT32 GeniPollOnce (VOID) {
  UINT32  St = Rd32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_STATUS);
  if (St != 0U) {
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_CLEAR, St);
  }
  if ((mBus.Phase == GENI_IDLE) || (St == 0U)) {
    return GENI_PENDING;
  }
  if (mBus.Phase == GENI_CANCELLING) {
    return (St & GENI_M_CMD_CANCEL) ? GeniFinish (FALSE) : GENI_PENDING;
  }
  if (mBus.Phase == GENI_ABORTING) {
    return (St & GENI_M_CMD_ABORT) ? GeniFinish (FALSE) : GENI_PENDING;
  }
  if ((St & GENI_M_ERRORS) != 0U) {
    return GeniFinish (FALSE);
  }

  if (mBus.Phase == GENI_TX_WAIT) {
    if ((St & GENI_M_TX_WATERMARK) != 0U) {
      if (mBus.TxBuffer != NULL) {
        GeniFeed ();
      } else {
        UINT32  I;
        for (I = 0; I < mBus.TxWords; ++I) {
          Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_FIFO, mBus.Tx[I]);
        }
        Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 0U);
        mBus.Phase = GENI_WRITE_DONE;
      }
    }
    if ((St & GENI_M_CMD_DONE) == 0U) {
      return GENI_PENDING;
    }
    if (mBus.Phase == GENI_TX_WAIT) {
      return GeniFinish (FALSE);
    }
  }

  if ((mBus.Phase == GENI_READ_DONE) && (mBus.RxBuffer != NULL)) {
    GeniDrain ();
    if ((St & GENI_M_CMD_DONE) == 0U) {
      return GENI_PENDING;
    }
    GeniDrain ();
    return GeniFinish (mBus.RxDone == mBus.RxTotal);
  }

  if ((St & GENI_M_CMD_DONE) == 0U) {
    return GENI_PENDING;
  }

  if (mBus.Phase == GENI_WRITE_DONE) {
    if (mBus.Reading == 0U) {
      return GeniFinish (TRUE);
    }
    if (mBus.RxBuffer != NULL) {
      UINT32  Mark = (mBus.RxFifoWords > 1U) ? (mBus.RxFifoWords - 1U) : 1U;
      Wr32 ((UINTN)QUP2_SE1_BASE + GENI_RX_WATERMARK, Mark);
      Wr32 ((UINTN)QUP2_SE1_BASE + GENI_RX_RFR_WM, mBus.RxFifoWords);
      Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_EN, GENI_M_IRQ_WANTED | GENI_M_RX_WATERMARK | GENI_M_RX_LAST);
      Wr32 ((UINTN)QUP2_SE1_BASE + GENI_RX_LEN, mBus.RxTotal);
    } else {
      Wr32 ((UINTN)QUP2_SE1_BASE + GENI_RX_LEN, mBus.RxLength);
    }
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_CMD0, (GENI_OP_READ << 27) | ((UINT32)WN8030_ADDRESS << 9));
    mBus.Phase = GENI_READ_DONE;
    return GENI_PENDING;
  }

  /* Simple 1-byte read */
  if ((Rd32 ((UINTN)QUP2_SE1_BASE + GENI_RX_FIFO_STATUS) & 0x01FFFFFFU) == 0U) {
    return GeniFinish (FALSE);
  }
  mBus.Data = (UINT8)Rd32 ((UINTN)QUP2_SE1_BASE + GENI_RX_FIFO);
  return GeniFinish (TRUE);
}

STATIC VOID GeniWriteCmd (CONST UINT8 *Bytes, UINT32 Length, BOOLEAN Hold) {
  UINT32  I;

  mBus.Tx[0]    = 0;
  mBus.Tx[1]    = 0;
  for (I = 0; I < Length; ++I) {
    mBus.Tx[I / 4U] |= (UINT32)Bytes[I] << (8U * (I % 4U));
  }
  mBus.TxWords = (UINT8)((Length + 3U) / 4U);
  mBus.Length  = Length;
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_LEN, Length);
  Wr32 (
    (UINTN)QUP2_SE1_BASE + GENI_M_CMD0,
    (GENI_OP_WRITE << 27) | ((UINT32)WN8030_ADDRESS << 9) | (Hold ? GENI_STOP_STRETCH : 0U)
    );
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 1U);
  mBus.Phase = GENI_TX_WAIT;
}

STATIC BOOLEAN GeniRunUntilDone (UINT32 TimeoutMs) {
  UINT32  Steps = TimeoutMs * 100U;   /* 10 us per step */
  UINT32  CancelSteps;
  INT32   Res = GENI_PENDING;

  while ((Steps > 0U) && ((Res = GeniPollOnce ()) == GENI_PENDING)) {
    gBS->Stall (10U);
    Steps--;
  }
  if (Res != GENI_PENDING) {
    return (Res == GENI_DONE);
  }

  /* Timed out: cancel, then abort if cancel does not settle */
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 0U);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_CMD_CTRL, GENI_CMD_CTRL_CANCEL);
  mBus.Phase = GENI_CANCELLING;
  for (CancelSteps = 0; CancelSteps < 200U; ++CancelSteps) {
    Res = GeniPollOnce ();
    if (Res != GENI_PENDING) {
      return FALSE;
    }
    gBS->Stall (100U);
  }

  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_CMD_CTRL, GENI_CMD_CTRL_ABORT);
  mBus.Phase = GENI_ABORTING;
  for (CancelSteps = 0; CancelSteps < 200U; ++CancelSteps) {
    Res = GeniPollOnce ();
    if (Res != GENI_PENDING) {
      return FALSE;
    }
    gBS->Stall (100U);
  }

  (VOID)GeniFinish (FALSE);
  return FALSE;
}

STATIC BOOLEAN I2cWriteByte (UINT8 Reg, UINT8 Value) {
  UINT8  Buf[2];

  if (mBus.Phase != GENI_IDLE) {
    return FALSE;
  }
  Buf[0]       = Reg;
  Buf[1]       = Value;
  mBus.Reading = 0U;
  GeniWriteCmd (Buf, 2U, FALSE);
  return GeniRunUntilDone (20U);
}

STATIC BOOLEAN I2cReadByte (UINT8 Reg, UINT8 *Value) {
  if (mBus.Phase != GENI_IDLE) {
    return FALSE;
  }
  mBus.Reading  = 1U;
  mBus.RxLength = 1U;
  GeniWriteCmd (&Reg, 1U, TRUE);
  if (!GeniRunUntilDone (20U)) {
    return FALSE;
  }
  *Value = mBus.Data;
  return TRUE;
}

STATIC BOOLEAN I2cWriteBuffer (CONST UINT8 *Bytes, UINT32 Length) {
  if ((mBus.Phase != GENI_IDLE) || (Bytes == NULL) || (Length == 0U)) {
    return FALSE;
  }
  mBus.Reading  = 0U;
  mBus.TxBuffer = Bytes;
  mBus.TxDone   = 0U;
  mBus.TxWords  = 0U;
  mBus.Length   = Length;
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_LEN, Length);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_CMD0, (GENI_OP_WRITE << 27) | ((UINT32)WN8030_ADDRESS << 9));
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 1U);
  mBus.Phase = GENI_TX_WAIT;
  return GeniRunUntilDone (30U + (Length / 16U));
}

STATIC BOOLEAN I2cReadFrame (UINT8 Frame[WN8030_FRAME_BYTES]) {
  UINT8  Reg = WN8030_REG_READ;

  if (mBus.Phase != GENI_IDLE) {
    return FALSE;
  }
  mBus.Reading  = 1U;
  mBus.RxBuffer = Frame;
  mBus.RxDone   = 0U;
  mBus.RxTotal  = WN8030_FRAME_BYTES;
  GeniWriteCmd (&Reg, 1U, TRUE);
  return GeniRunUntilDone (20U);
}

/* ---------------------------------------------------------------------------
 * Hardware setup: TLMM pins, RPMh rails, GCC clocks, QUP2 SE1 GENI I2C
 * --------------------------------------------------------------------------- */

STATIC VOID SetupPins (VOID) {
  UINT32  Cfg;

  /* Mask GIC summary interrupts on IRQ/Hall lines before configuring. */
  Wr32 (PinAddr (PIN_IRQ) + TLMM_INTR_CFG, Rd32 (PinAddr (PIN_IRQ) + TLMM_INTR_CFG) & ~1U);
  Wr32 (PinAddr (PIN_LID) + TLMM_INTR_CFG, Rd32 (PinAddr (PIN_LID) + TLMM_INTR_CFG) & ~1U);
  Wr32 (PinAddr (PIN_TABLET) + TLMM_INTR_CFG, Rd32 (PinAddr (PIN_TABLET) + TLMM_INTR_CFG) & ~1U);

  PinSetOut (PIN_RESET, FALSE);
  Wr32 (PinAddr (PIN_RESET) + TLMM_CTL, 1U << 9);
  PinSetOut (PIN_SLEEP, FALSE);
  Wr32 (PinAddr (PIN_SLEEP) + TLMM_CTL, (1U << 9) | 1U);
  Wr32 (PinAddr (PIN_STATUS) + TLMM_CTL, 0U);
  Wr32 (PinAddr (PIN_IRQ) + TLMM_CTL, Rd32 (PinAddr (PIN_IRQ) + TLMM_CTL) & 3U);
  Wr32 (PinAddr (PIN_SDA) + TLMM_CTL, 1U << 2);
  Wr32 (PinAddr (PIN_SCL) + TLMM_CTL, 1U << 2);
  Wr32 (PinAddr (PIN_LID) + TLMM_CTL, 3U);
  Wr32 (PinAddr (PIN_TABLET) + TLMM_CTL, 3U);

  /* Latch rising edges on GPIO 62 in INTR_STATUS without enabling GIC delivery. */
  Cfg  = Rd32 (PinAddr (PIN_IRQ) + TLMM_INTR_CFG) & ~((7U << 5) | (3U << 2) | (1U << 1) | 1U);
  Cfg |= (3U << 5) | (1U << 2) | (1U << 1) | (1U << 4);
  Wr32 (PinAddr (PIN_IRQ) + TLMM_INTR_CFG, Cfg);
  Wr32 (PinAddr (PIN_IRQ) + TLMM_INTR_STATUS, 0U);
}

STATIC BOOLEAN CmdDbFind (CONST UINT8 *Db, UINT32 Bytes, CONST CHAR8 *Name, UINT32 *OutAddr) {
  CHAR8   Id[8];
  UINT32  I, S;

  if ((Db == NULL) || (Bytes < 144U) || (sc_le32 (Db + 4) != CMD_DB_MAGIC)) {
    return FALSE;
  }

  ZeroMem (Id, sizeof (Id));
  for (I = 0; (I < 8U) && (Name[I] != '\0'); ++I) {
    Id[I] = Name[I];
  }

  for (S = 0; S < 8U; ++S) {
    CONST UINT8  *Slave = Db + 8U + 16U * S;
    UINT32       Heads, Count, E;
    if (sc_le16 (Slave) == 0U) {
      break;
    }
    Heads = 144U + (UINT32)sc_le16 (Slave + 2);
    Count = (UINT32)sc_le16 (Slave + 6);
    if ((Heads > Bytes) || (Count * 24U > Bytes - Heads)) {
      return FALSE;
    }
    for (E = 0; E < Count; ++E) {
      CONST UINT8  *Entry = Db + Heads + 24U * E;
      if (CompareMem (Entry, Id, 8U) == 0) {
        *OutAddr = sc_le32 (Entry + 16);
        return (*OutAddr != 0U);
      }
    }
  }

  return FALSE;
}

STATIC VOID RpmhActiveWrite (UINT32 DrvId, UINT32 Addr, UINT32 Value) {
  BOOLEAN  V3         = (((DrvId >> 16) & 0xFFU) >= 3U);
  UINT32   Stride     = 672U;
  UINT32   Base       = Stride * RPMH_TCS_INDEX;
  UINT32   IrqClr     = V3 ? 0x08U : 0x08U;
  UINT32   WaitCmpl   = V3 ? 0x20U : 0x10U;
  UINT32   CtrlOff    = V3 ? 0x24U : 0x14U;
  UINT32   CmdEnOff   = V3 ? 0x2CU : 0x1CU;
  UINT32   MsgIdOff   = V3 ? 0x34U : 0x30U;
  UINT32   CmdAddrOff = V3 ? 0x38U : 0x34U;
  UINT32   CmdDataOff = V3 ? 0x3CU : 0x38U;
  UINTN    TcsBase    = (UINTN)RPMH_RSC_BASE + RSC_TCS_OFFSET;

  Wr32 (TcsBase + Base + CtrlOff, 0U);
  Wr32 (TcsBase + IrqClr, 1U << RPMH_TCS_INDEX);
  Wr32 (TcsBase + Base + MsgIdOff, 8U | (1U << 8) | (1U << 16));
  Wr32 (TcsBase + Base + CmdAddrOff, Addr);
  Wr32 (TcsBase + Base + CmdDataOff, Value);
  Wr32 (TcsBase + Base + WaitCmpl, 1U);
  Wr32 (TcsBase + Base + CmdEnOff, 1U);
  Wr32 (TcsBase + Base + CtrlOff, 1U << 16);
  Wr32 (TcsBase + Base + CtrlOff, (1U << 16) | (1U << 24));
  gBS->Stall (2000U);
  Wr32 (TcsBase + IrqClr, 1U << RPMH_TCS_INDEX);
  Wr32 (TcsBase + Base + CtrlOff, 0U);
  Wr32 (TcsBase + Base + CmdEnOff, 0U);
}

STATIC BOOLEAN SetupRails (VOID) {
  UINT8   *DbCopy;
  UINT32  I, Ldo12, Ldo13, DrvId;

  DbCopy = AllocatePool (CMD_DB_SIZE);
  if (DbCopy == NULL) {
    return FALSE;
  }
  for (I = 0; I < CMD_DB_SIZE; I += 4U) {
    UINT32  W = Rd32 ((UINTN)CMD_DB_BASE + I);
    CopyMem (DbCopy + I, &W, 4U);
  }

  if (!CmdDbFind (DbCopy, CMD_DB_SIZE, "ldob12", &Ldo12) ||
      !CmdDbFind (DbCopy, CMD_DB_SIZE, "ldob13", &Ldo13))
  {
    FreePool (DbCopy);
    return FALSE;
  }
  FreePool (DbCopy);

  DrvId = Rd32 ((UINTN)RPMH_RSC_BASE);
  RpmhActiveWrite (DrvId, Ldo12 + 8U, 7U);
  RpmhActiveWrite (DrvId, Ldo12, 1800U);
  RpmhActiveWrite (DrvId, Ldo12 + 4U, 1U);

  RpmhActiveWrite (DrvId, Ldo13 + 8U, 7U);
  RpmhActiveWrite (DrvId, Ldo13, 3296U);
  RpmhActiveWrite (DrvId, Ldo13 + 4U, 1U);
  return TRUE;
}

STATIC BOOLEAN SetupClocks (VOID) {
  STATIC CONST UINT32  Halts[5] = { 0x233D4U, 0x233D0U, 0x233CCU, 0x23004U, 0x1E13CU };
  UINT32               I;

  Wr32 ((UINTN)GCC_BASE + GCC_GPLL0_ENABLE, Rd32 ((UINTN)GCC_BASE + GCC_GPLL0_ENABLE) | 1U);
  for (I = 0; (I < 10000U) && ((Rd32 ((UINTN)GCC_BASE + GCC_GPLL0_MODE) & (1U << 31)) == 0U); ++I) {
    gBS->Stall (10U);
  }

  Wr32 ((UINTN)GCC_BASE + GCC_QUP2_VOTE, Rd32 ((UINTN)GCC_BASE + GCC_QUP2_VOTE) | GCC_QUP2_VOTE_BITS);
  for (I = 0; I < 2000U; ++I) {
    BOOLEAN  Ready = TRUE;
    UINT32   H;
    for (H = 0; H < 5U; ++H) {
      UINT32  V = Rd32 ((UINTN)GCC_BASE + Halts[H]);
      if (((V & CBCR_CLK_OFF) != 0U) && ((V & 2U) == 0U)) {
        Ready = FALSE;
        break;
      }
    }
    if (Ready) {
      return TRUE;
    }
    gBS->Stall (10U);
  }

  return FALSE;
}

STATIC UINT64 DfsLevelHz (UINT32 Level) {
  UINTN   Rcg = (UINTN)GCC_BASE + GCC_QUP2_S1_RCG;
  UINT32  Cfg = Rd32 (Rcg + 0x1CU + 4U * Level);
  UINT32  Src = (Cfg >> 8) & 7U;
  UINT32  Mod = (Cfg >> 12) & 3U;
  UINT32  Hid = Cfg & 0x1FU;
  UINT64  Rate;

  Rate = (Src == 0U) ? 19200000ULL : (Src == 1U) ? 600000000ULL : (Src == 6U) ? 300000000ULL : 0ULL;
  if (Hid != 0U) {
    Rate = (Rate * 2ULL) / (Hid + 1U);
  }
  if (Mod != 0U) {
    UINT32  M = Rd32 (Rcg + 0x5CU + 4U * Level) & 0xFFFFU;
    UINT32  N = ((~Rd32 (Rcg + 0x9CU + 4U * Level)) & 0xFFFFU) + M;
    if (N != 0U) {
      Rate = (Rate * M) / N;
    }
  }
  return Rate;
}

STATIC BOOLEAN SetupBus (VOID) {
  UINT32  Proto;
  UINT32  L;
  UINT32  Level = 0xFFU;

  Proto = (Rd32 ((UINTN)QUP2_SE1_BASE + GENI_FW_REVISION) >> 8) & 0xFFU;
  if (Proto != GENI_PROTO_I2C) {
    DEBUG ((DEBUG_WARN, "ShengCoverKbd: QUP2 SE1 proto=0x%x != I2C\n", Proto));
    return FALSE;
  }

  for (L = 0; L < 8U; ++L) {
    if (DfsLevelHz (L) == 19200000ULL) {
      Level = L;
      break;
    }
  }

  if (Level != 0xFFU) {
    Wr32 ((UINTN)QUP2_SE1_BASE + 0x028U, Rd32 ((UINTN)QUP2_SE1_BASE + 0x028U) | 0x7FU);
    Wr32 ((UINTN)QUP2_SE1_BASE + 0xE30U, Rd32 ((UINTN)QUP2_SE1_BASE + 0xE30U) | 0x0FU);
    Wr32 ((UINTN)QUP2_SE1_BASE + 0x024U, 0x7FU);
    Wr32 ((UINTN)QUP2_SE1_BASE + 0x020U, 1U);
    Wr32 ((UINTN)QUP2_SE1_BASE + 0xE18U, 0U);
    Wr32 ((UINTN)QUP2_SE1_BASE + 0x07CU, Level);
    /* 1000 kHz: divider=1, tHigh=2, tLow=8, cycle=18 */
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_CLK_CFG, (1U << 4) | 1U);
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_SCL_COUNTERS, (2U << 20) | (8U << 10) | 18U);
  } else if (((Rd32 ((UINTN)QUP2_SE1_BASE + GENI_CLK_CFG) & 1U) == 0U) ||
             (Rd32 ((UINTN)QUP2_SE1_BASE + GENI_SCL_COUNTERS) == 0U))
  {
    return FALSE;
  }

  if (((Rd32 ((UINTN)QUP2_SE1_BASE + GENI_IF_DISABLE) & 1U) != 0U) ||
      ((Rd32 ((UINTN)QUP2_SE1_BASE + GENI_CLK_CFG) & 1U) == 0U) ||
      (Rd32 ((UINTN)QUP2_SE1_BASE + GENI_SCL_COUNTERS) == 0U))
  {
    return FALSE;
  }

  ZeroMem (&mBus, sizeof (mBus));
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_DMA_MODE, 0U);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_PACK0, 0x7F8FEU);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_PACK1, 0xFFEFEU);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_RX_PACK0, 0x7F8FEU);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_RX_PACK1, 0xFFEFEU);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_BYTE_GRAN, 0U);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 0U);
  mBus.TxFifoWords = FifoWords (Rd32 ((UINTN)QUP2_SE1_BASE + GENI_HW_PARAM_0));
  mBus.RxFifoWords = FifoWords (Rd32 ((UINTN)QUP2_SE1_BASE + GENI_HW_PARAM_1));
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_CLEAR, 0xFFFFFFFFU);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_EN, GENI_M_IRQ_WANTED);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_SE_IRQ_EN, Rd32 ((UINTN)QUP2_SE1_BASE + GENI_SE_IRQ_EN) | GENI_SE_M_IRQ_EN);
  return TRUE;
}

STATIC BOOLEAN RomWrite (UINT8 Val) {
  return I2cWriteByte (WN8030_REG_WRITE, Val);
}

STATIC INT32 RomRead (VOID) {
  UINT8  V = 0;
  return I2cReadByte (WN8030_REG_WRITE, &V) ? (INT32)V : -1;
}

STATIC INT32 RomState (VOID) {
  return RomWrite (WN8030_ROM_STATE) ? RomRead () : -1;
}

STATIC BOOLEAN ControlCmd (UINT8 Cmd, UINT8 Val) {
  UINT8   Out[1 + WN8030_COMMAND_BYTES];
  UINT32  N = sc_wn8030_control (Out, Cmd, &Val, 1U);
  return (N != 0U) && I2cWriteBuffer (Out, N);
}

STATIC BOOLEAN PowerOnAndLoad (CONST UINT8 *Image, UINT32 Size) {
  UINT32  CodeSize = 0;
  UINT32  N;
  UINT32  Offset;
  UINT32  Next = 0;
  INT32   Id, St;
  UINT8   Cmd[1 + WN8030_DATA_COMMAND_BYTES];

  if (sc_wn8030_image_check (Image, Size, &CodeSize) != 0) {
    DEBUG ((DEBUG_WARN, "ShengCoverKbd: invalid MCU_Upgrade.bin\n"));
    return FALSE;
  }

  PinSetOut (PIN_SLEEP, FALSE);
  PinSetOut (PIN_RESET, FALSE);
  gBS->Stall (10000U);
  PinSetOut (PIN_RESET, TRUE);
  gBS->Stall (20000U);
  PinSetOut (PIN_SLEEP, TRUE);
  gBS->Stall (5000U);

  if (!RomWrite (WN8030_ROM_ID)) {
    return FALSE;
  }
  Id = RomRead ();
  St = RomState ();
  if ((Id != (INT32)WN8030_BOOT_ID) || (St != (INT32)WN8030_ROM_IDLE)) {
    DEBUG ((DEBUG_WARN, "ShengCoverKbd: unexpected ROM id=0x%x state=%d\n", Id, St));
    return FALSE;
  }

  N = sc_wn8030_header_command (Cmd, Image, CodeSize);
  if (!I2cWriteBuffer (Cmd, N) || (RomState () != (INT32)WN8030_ROM_HEADER)) {
    DEBUG ((DEBUG_WARN, "ShengCoverKbd: ROM header rejected\n"));
    return FALSE;
  }

  for (Offset = 0U; Offset < CodeSize; Offset = Next) {
    N = sc_wn8030_data_command (Cmd, Image, CodeSize, Offset, &Next);
    if ((N == 0U) || !I2cWriteBuffer (Cmd, N)) {
      DEBUG ((DEBUG_WARN, "ShengCoverKbd: firmware chunk failed at %u\n", Offset));
      return FALSE;
    }
  }

  if (!RomWrite (WN8030_ROM_VERIFY)) {
    return FALSE;
  }
  gBS->Stall (10000U);
  if (RomState () != (INT32)WN8030_ROM_VERIFIED) {
    DEBUG ((DEBUG_WARN, "ShengCoverKbd: firmware verify failed\n"));
    return FALSE;
  }

  Wr32 (PinAddr (PIN_IRQ) + TLMM_INTR_STATUS, 0U);
  if (!RomWrite (WN8030_ROM_BOOT)) {
    return FALSE;
  }
  gBS->Stall (50000U);

  (VOID)ControlCmd (WN8030_CMD_KEYBOARD_POWER, 1U);
  mAttached     = FALSE;
  mIrqWasLow    = !PinLevel (PIN_IRQ);
  mInputEnabled = PinLevel (PIN_LID) && PinLevel (PIN_TABLET);
  sc_key_reset (&mKeyState);
  return TRUE;
}

STATIC VOID ResetHardware (VOID) {
  UINT32  Wait;

  if (mTimer != NULL) {
    gBS->SetTimer (mTimer, TimerCancel, 0);
  }

  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_EN, 0U);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_TX_WATERMARK, 0U);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_RX_WATERMARK, 0U);
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_SE_IRQ_EN, Rd32 ((UINTN)QUP2_SE1_BASE + GENI_SE_IRQ_EN) & ~GENI_SE_M_IRQ_EN);
  if ((Rd32 ((UINTN)QUP2_SE1_BASE + 0x40U) & 1U) != 0U) {
    Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_CMD_CTRL, GENI_CMD_CTRL_ABORT);
    for (Wait = 0; (Wait < 200U) && ((Rd32 ((UINTN)QUP2_SE1_BASE + 0x40U) & 1U) != 0U); ++Wait) {
      gBS->Stall (100U);
    }
  }
  Wr32 ((UINTN)QUP2_SE1_BASE + GENI_M_IRQ_CLEAR, 0xFFFFFFFFU);

  PinSetOut (PIN_SLEEP, FALSE);
  PinSetOut (PIN_RESET, FALSE);
  Wr32 (PinAddr (PIN_IRQ) + TLMM_INTR_CFG, Rd32 (PinAddr (PIN_IRQ) + TLMM_INTR_CFG) & ~((1U << 4) | 1U));
  Wr32 (PinAddr (PIN_IRQ) + TLMM_INTR_STATUS, 0U);
  mBus.Phase = GENI_IDLE;
}

/* ---------------------------------------------------------------------------
 * Timer poll loop + ExitBootServices
 * --------------------------------------------------------------------------- */

STATIC VOID ProcessFrame (CONST UINT8 Frame[WN8030_FRAME_BYTES], BOOLEAN *WasValid) {
  SC_WN8030_FRAME  F;
  SC_KEY_EVENT     Events[6];
  UINT32           Count, I;

  *WasValid = FALSE;
  if (sc_wn8030_parse (Frame, &F) == SC_FRAME_INVALID) {
    return;
  }
  *WasValid = TRUE;

  if (F.Kind == SC_FRAME_ATTACH) {
    if (F.Attached == 1) {
      mAttached = TRUE;
      (VOID)ControlCmd (WN8030_CMD_KEYBOARD_POWER, 1U);
    } else if (F.Attached == 0) {
      mAttached = FALSE;
      sc_key_reset (&mKeyState);
    }
  } else if ((F.Kind == SC_FRAME_KEYBOARD) && (F.Length >= WN8030_KEYBOARD_REPORT)) {
    mAttached = TRUE;
    Count = sc_key_step_report (&mKeyState, F.Report, mInputEnabled, Events, 6U);
    for (I = 0; I < Count; ++I) {
      PushKey (Events[I].ScanCode, Events[I].UnicodeChar);
    }
  }
}

STATIC
VOID
EFIAPI
Poll (
  IN EFI_EVENT  Event,
  IN VOID       *Context
  )
{
  BOOLEAN       LidOpen, TabletOpen, NewEnabled;
  UINTN         N;
  BOOLEAN       PrevValid = FALSE;
  BOOLEAN       BudgetHit = FALSE;
  SC_KEY_EVENT  Rep;
  UINT8         Frame[WN8030_FRAME_BYTES];

  (VOID)Event;
  (VOID)Context;
  if (mExited || !mStarted || mInitFailed) {
    return;
  }

  mTickCounter++;
  mKeepaliveCounter++;
  mInsuranceCounter++;

  LidOpen    = PinLevel (PIN_LID);
  TabletOpen = PinLevel (PIN_TABLET);
  NewEnabled = LidOpen && TabletOpen;
  if (NewEnabled != mInputEnabled) {
    mInputEnabled = NewEnabled;
    if (!NewEnabled) {
      sc_key_reset (&mKeyState);
    }
  }

  /* Drain pending frames using edge latch + high-IRQ guard */
  for (N = 0; N < DRAIN_BUDGET; ++N) {
    BOOLEAN  Edge  = (Rd32 (PinAddr (PIN_IRQ) + TLMM_INTR_STATUS) & 1U) != 0U;
    BOOLEAN  High  = PinLevel (PIN_IRQ);
    BOOLEAN  Ready = Edge || (High && (N == 0U ? mIrqWasLow : PrevValid));
    BOOLEAN  Valid = FALSE;

    if (!Ready) {
      break;
    }

    if (Edge) {
      Wr32 (PinAddr (PIN_IRQ) + TLMM_INTR_STATUS, 0U);
    }

    if (!I2cReadFrame (Frame)) {
      if (++mConsecErrors >= MAX_CONSEC_ERRORS) {
        gBS->SetTimer (mTimer, TimerCancel, 0);
        DEBUG ((DEBUG_WARN, "ShengCoverKbd: too many I2C read errors, polling stopped\n"));
        return;
      }
      PrevValid = FALSE;
      break;
    }

    mConsecErrors     = 0;
    mInsuranceCounter = 0;
    ProcessFrame (Frame, &Valid);
    PrevValid = Valid;
    if (!Valid) {
      break;
    }
    if ((N + 1U == DRAIN_BUDGET) && PinLevel (PIN_IRQ)) {
      BudgetHit = TRUE;
    }
  }

  mIrqWasLow = !PinLevel (PIN_IRQ) || BudgetHit;

  if (mInsuranceCounter >= INSURANCE_TICKS) {
    BOOLEAN  Valid = FALSE;
    mInsuranceCounter = 0;
    if (I2cReadFrame (Frame)) {
      mConsecErrors = 0;
      ProcessFrame (Frame, &Valid);
    }
  }

  if (mKeepaliveCounter >= KEEPALIVE_TICKS) {
    mKeepaliveCounter = 0;
    if (mAttached) {
      PinSetOut (PIN_SLEEP, TRUE);
      (VOID)ControlCmd (WN8030_CMD_KEYBOARD_POWER, 1U);
    }
  }

  if (sc_key_tick_repeat (&mKeyState, mInputEnabled, &Rep)) {
    PushKey (Rep.ScanCode, Rep.UnicodeChar);
  }
}

STATIC
VOID
EFIAPI
OnExitBootServices (
  IN EFI_EVENT  Event,
  IN VOID       *Context
  )
{
  (VOID)Event;
  (VOID)Context;
  mExited = TRUE;
  if (mStarted) {
    ResetHardware ();
  }
}

/* ---------------------------------------------------------------------------
 * ESP firmware loader + ConIn registration
 * --------------------------------------------------------------------------- */

STATIC
EFI_STATUS
TryReadFirmwareFromHandle (
  IN  EFI_HANDLE  Volume,
  OUT UINT8       **OutData,
  OUT UINT32      *OutSize
  )
{
  EFI_STATUS                       Status;
  EFI_SIMPLE_FILE_SYSTEM_PROTOCOL  *Fs;
  EFI_FILE_PROTOCOL                *Root = NULL;
  EFI_FILE_PROTOCOL                *File = NULL;
  EFI_FILE_INFO                    *Info = NULL;
  UINTN                            InfoSize = 0;
  UINTN                            ReadSize;
  VOID                             *Data;

  Status = gBS->HandleProtocol (Volume, &gEfiSimpleFileSystemProtocolGuid, (VOID **)&Fs);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = Fs->OpenVolume (Fs, &Root);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = Root->Open (Root, &File, L"\\EFI\\UniXNU\\MCU_Upgrade.bin", EFI_FILE_MODE_READ, 0);
  Root->Close (Root);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = File->GetInfo (File, &gEfiFileInfoGuid, &InfoSize, NULL);
  if (Status != EFI_BUFFER_TOO_SMALL) {
    File->Close (File);
    return EFI_DEVICE_ERROR;
  }

  Info = AllocatePool (InfoSize);
  if (Info == NULL) {
    File->Close (File);
    return EFI_OUT_OF_RESOURCES;
  }

  Status = File->GetInfo (File, &gEfiFileInfoGuid, &InfoSize, Info);
  if (EFI_ERROR (Status) || ((Info->Attribute & EFI_FILE_DIRECTORY) != 0) ||
      (Info->FileSize < WN8030_IMAGE_MIN) || (Info->FileSize > (1U << 20)))
  {
    FreePool (Info);
    File->Close (File);
    return EFI_NOT_FOUND;
  }

  ReadSize = (UINTN)Info->FileSize;
  FreePool (Info);

  Data = AllocatePool (ReadSize);
  if (Data == NULL) {
    File->Close (File);
    return EFI_OUT_OF_RESOURCES;
  }

  Status = File->Read (File, &ReadSize, Data);
  File->Close (File);
  if (EFI_ERROR (Status)) {
    FreePool (Data);
    return Status;
  }

  *OutData = (UINT8 *)Data;
  *OutSize = (UINT32)ReadSize;
  return EFI_SUCCESS;
}

STATIC
VOID
EFIAPI
OnSimpleFs (
  IN EFI_EVENT  Event,
  IN VOID       *Context
  )
{
  EFI_STATUS  Status;
  EFI_HANDLE  *Handles = NULL;
  UINTN       Count = 0;
  UINTN       Index;
  UINT8       *FwData = NULL;
  UINT32      FwSize = 0;
  BOOLEAN     Ok;

  (VOID)Event;
  (VOID)Context;
  if (mStarted || mInitFailed || mExited) {
    return;
  }

  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiSimpleFileSystemProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status) || (Handles == NULL)) {
    return;
  }

  for (Index = 0; Index < Count; ++Index) {
    if (!EFI_ERROR (TryReadFirmwareFromHandle (Handles[Index], &FwData, &FwSize))) {
      break;
    }
  }
  FreePool (Handles);

  if (FwData == NULL) {
    /* ESP volume may not be mounted yet; wait for subsequent SimpleFileSystem notifications. */
    return;
  }

  DEBUG ((DEBUG_INFO, "ShengCoverKbd: loaded MCU_Upgrade.bin (%u bytes), initializing WN8030\n", FwSize));

  SetupPins ();
  Ok = SetupRails () && SetupClocks () && SetupBus () && PowerOnAndLoad (FwData, FwSize);
  FreePool (FwData);

  if (!Ok) {
    DEBUG ((DEBUG_WARN, "ShengCoverKbd: WN8030 init failed (cover detached?), disabling\n"));
    ResetHardware ();
    mInitFailed = TRUE;
    return;
  }

  mStarted = TRUE;
  Status   = gBS->SetTimer (mTimer, TimerPeriodic, EFI_TIMER_PERIOD_MILLISECONDS (POLL_INTERVAL_MS));
  if (EFI_ERROR (Status)) {
    DEBUG ((DEBUG_WARN, "ShengCoverKbd: SetTimer failed: %r\n", Status));
    ResetHardware ();
    mStarted    = FALSE;
    mInitFailed = TRUE;
    return;
  }

  DEBUG ((DEBUG_INFO, "ShengCoverKbd: WN8030 online (10 ms polled)\n"));
}

STATIC
EFI_STATUS
AddToConIn (
  VOID
  )
{
  EFI_STATUS                Status;
  UINTN                     OldSize, OurSize, NewSize, InstSize;
  UINT32                    Attributes;
  UINT8                     *Old;
  EFI_DEVICE_PATH_PROTOCOL  *Walker;
  EFI_DEVICE_PATH_PROTOCOL  *Instance;
  EFI_DEVICE_PATH_PROTOCOL  *NewPath;

  OurSize = GetDevicePathSize ((EFI_DEVICE_PATH_PROTOCOL *)&mPath);
  OldSize = 0;
  Status  = gRT->GetVariable (EFI_CON_IN_VARIABLE_NAME, &gEfiGlobalVariableGuid, &Attributes, &OldSize, NULL);
  if (Status == EFI_NOT_FOUND) {
    return gRT->SetVariable (
                  EFI_CON_IN_VARIABLE_NAME,
                  &gEfiGlobalVariableGuid,
                  EFI_VARIABLE_BOOTSERVICE_ACCESS | EFI_VARIABLE_RUNTIME_ACCESS,
                  OurSize,
                  &mPath
                  );
  }

  if (Status != EFI_BUFFER_TOO_SMALL) {
    return Status;
  }

  Old = AllocatePool (OldSize);
  if (Old == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }

  Status = gRT->GetVariable (EFI_CON_IN_VARIABLE_NAME, &gEfiGlobalVariableGuid, &Attributes, &OldSize, Old);
  if (EFI_ERROR (Status)) {
    FreePool (Old);
    return Status;
  }

  Walker = (EFI_DEVICE_PATH_PROTOCOL *)Old;
  while (Walker != NULL) {
    Instance = GetNextDevicePathInstance (&Walker, &InstSize);
    if (Instance == NULL) {
      break;
    }

    if ((InstSize >= sizeof (VENDOR_DEVICE_PATH)) &&
        (CompareMem (Instance, &mPath, sizeof (VENDOR_DEVICE_PATH)) == 0))
    {
      FreePool (Instance);
      FreePool (Old);
      return EFI_SUCCESS;
    }

    FreePool (Instance);
  }

  NewPath = AppendDevicePathInstance (
              (CONST EFI_DEVICE_PATH_PROTOCOL *)Old,
              (CONST EFI_DEVICE_PATH_PROTOCOL *)&mPath
              );
  FreePool (Old);
  if (NewPath == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }

  NewSize = GetDevicePathSize (NewPath);
  Status  = gRT->SetVariable (EFI_CON_IN_VARIABLE_NAME, &gEfiGlobalVariableGuid, Attributes, NewSize, NewPath);
  FreePool (NewPath);
  return Status;
}

EFI_STATUS
EFIAPI
ShengCoverKeyboardDxeEntry (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  EFI_STATUS  Status;

  (VOID)ImageHandle;
  (VOID)SystemTable;

  Status = gBS->CreateEvent (EVT_NOTIFY_WAIT, TPL_NOTIFY, KeyWait, NULL, &mInput.WaitForKey);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = gBS->CreateEvent (EVT_TIMER | EVT_NOTIFY_SIGNAL, TPL_CALLBACK, Poll, NULL, &mTimer);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = gBS->CreateEventEx (
                  EVT_NOTIFY_SIGNAL,
                  TPL_CALLBACK,
                  OnExitBootServices,
                  NULL,
                  &gEfiEventExitBootServicesGuid,
                  &mExitEvent
                  );
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = gBS->InstallMultipleProtocolInterfaces (
                  &mHandle,
                  &gEfiDevicePathProtocolGuid,
                  &mPath,
                  &gEfiSimpleTextInProtocolGuid,
                  &mInput,
                  NULL
                  );
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = AddToConIn ();
  DEBUG ((DEBUG_INFO, "ShengCoverKbd: ConIn %r\n", Status));
  gBS->ConnectController (mHandle, NULL, NULL, TRUE);

  mFsEvent = EfiCreateProtocolNotifyEvent (
               &gEfiSimpleFileSystemProtocolGuid,
               TPL_CALLBACK,
               OnSimpleFs,
               NULL,
               &mFsRegistration
               );
  OnSimpleFs (NULL, NULL);
  return EFI_SUCCESS;
}
