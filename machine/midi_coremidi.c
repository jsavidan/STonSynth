#include <CoreMIDI/CoreMIDI.h>
#include <math.h>
#include <stdint.h>
#include "at2150.h"

extern void STORE_B_ff8800(unsigned char v);
extern void STORE_B_ff8802(unsigned char v);

static MIDIClientRef g_midi_client = 0;
static MIDIPortRef   g_midi_in_port = 0;

static uint16_t midi_note_to_ym_period(uint8_t note)
{
    double freq = 440.0 * pow(2.0, ((double)note - 69.0) / 12.0);
    double period = 2000000.0 / (16.0 * freq);
    if (period < 1.0) period = 1.0;
    if (period > 4095.0) period = 4095.0;
    return (uint16_t)llround(period);
}

static void at2150_midi_read_proc(const MIDIPacketList *pktlist,
                                  void *refCon,
                                  void *connRefCon)
{
    (void)refCon;
    (void)connRefCon;

    const MIDIPacket *pkt = &pktlist->packet[0];
    for (UInt32 i = 0; i < pktlist->numPackets; i++) {
        for (UInt16 j = 0; j < pkt->length; ) {
            uint8_t status = pkt->data[j];
            if (status >= 0xF8) { /* real-time clock / active sensing */
                j++;
                continue;
            }

            uint8_t type = status & 0xF0;
            if (type == 0x90 && j + 2 < pkt->length) {
                uint8_t note = pkt->data[j + 1] & 0x7F;
                uint8_t vel  = pkt->data[j + 2] & 0x7F;
                if (vel > 0) {
                    uint16_t p = midi_note_to_ym_period(note);
                    STORE_B_ff8800(0); STORE_B_ff8802((uint8_t)(p & 0xFF));
                    STORE_B_ff8800(1); STORE_B_ff8802((uint8_t)((p >> 8) & 0x0F));
                    STORE_B_ff8800(7); STORE_B_ff8802(0xFE);
                    STORE_B_ff8800(8); STORE_B_ff8802(0x0F);
                } else {
                    STORE_B_ff8800(8); STORE_B_ff8802(0x00);
                }
                j += 3;
            } else if (type == 0x80 && j + 2 < pkt->length) {
                STORE_B_ff8800(8); STORE_B_ff8802(0x00);
                j += 3;
            } else if (type == 0xB0 && j + 2 < pkt->length) {
                uint8_t cc  = pkt->data[j + 1] & 0x7F;
                uint8_t val = pkt->data[j + 2] & 0x7F;
                if (cc == 74) {
                    at2150_write_w(AT2150_REG_CUTOFF, (uint16_t)((val * 255) / 127));
                } else if (cc == 71) {
                    at2150_write_w(AT2150_REG_RESONANCE, (uint16_t)((val * 15) / 127));
                } else if (cc == 64) {
                    uint16_t mode = (uint16_t)(at2150_read_w(AT2150_REG_CTRL) & AT2150_CTRL_MODE_MASK);
                    uint16_t ctrl = (val >= 64) ? (AT2150_CTRL_EN_MASK | mode) : mode;
                    at2150_write_w(AT2150_REG_CTRL, ctrl);
                }
                j += 3;
            } else {
                j++;
            }
        }
        pkt = MIDIPacketNext(pkt);
    }
}

int at2150_midi_open_source(ItemCount index)
{
    if (index >= MIDIGetNumberOfSources()) {
        return -1;
    }

    if (!g_midi_client) {
        if (MIDIClientCreate(CFSTR("STonSynthMIDI"), NULL, NULL, &g_midi_client) != noErr) {
            return -1;
        }
    }
    if (!g_midi_in_port) {
        if (MIDIInputPortCreate(g_midi_client, CFSTR("Input"),
                                at2150_midi_read_proc, NULL, &g_midi_in_port) != noErr) {
            return -1;
        }
    }

    MIDIEndpointRef src = MIDIGetSource(index);
    if (!src) {
        return -1;
    }
    return (MIDIPortConnectSource(g_midi_in_port, src, NULL) == noErr) ? 0 : -1;
}

void at2150_midi_close(void)
{
    if (g_midi_in_port) {
        MIDIPortDispose(g_midi_in_port);
        g_midi_in_port = 0;
    }
    if (g_midi_client) {
        MIDIClientDispose(g_midi_client);
        g_midi_client = 0;
    }
}


static char g_midi_name_buf[128];

int at2150_midi_count(void)
{
    return (int)MIDIGetNumberOfSources();
}

const char *at2150_midi_name(int index)
{
    ItemCount n = MIDIGetNumberOfSources();
    if (index < 0 || (ItemCount)index >= n) {
        return NULL;
    }

    MIDIEndpointRef ep = MIDIGetSource((ItemCount)index);
    CFStringRef name = NULL;
    if (ep && MIDIObjectGetStringProperty(ep, kMIDIPropertyName, &name) == noErr && name) {
        Boolean ok = CFStringGetCString(name,
                                        g_midi_name_buf,
                                        (CFIndex)sizeof(g_midi_name_buf),
                                        kCFStringEncodingUTF8);
        CFRelease(name);
        if (ok) {
            return g_midi_name_buf;
        }
    }
    snprintf(g_midi_name_buf, sizeof(g_midi_name_buf), "MIDI Source %d", index);
    return g_midi_name_buf;
}


