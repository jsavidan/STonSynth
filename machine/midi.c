/*
 * midi.c - Atari ST MIDI ACIA bridge with macOS CoreMIDI virtual port
 *
 * Part of STonSynth (based on STonC (C) 1998-2004 Laurent Vogel)
 * Covered by the GPL version 2 or later; see COPYING for details
 */

#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <pthread.h>
#include <time.h>
#ifndef _WIN32
#include <fcntl.h>
#include <unistd.h>
#endif

#ifdef STONSYNTH_HAS_COREMIDI
#include <CoreMIDI/CoreMIDI.h>
#include <CoreFoundation/CoreFoundation.h>
#endif

#include "defs.h"
#include "utils.h"
#include "main.h"
#include "acia.h"
#include "emulc.h"

extern Acia midi_acia;

static void init_midi_fifo_from_env(void);

/* Thread-safe ring buffer for incoming MIDI bytes (CoreMIDI thread -> 68000 ACIA thread) */
#define MIDI_BUF_SIZE 1024

static struct {
    uint8_t buf[MIDI_BUF_SIZE];
    uint16_t head;
    uint16_t tail;
    pthread_mutex_t lock;
    int initialized;
#ifdef STONSYNTH_HAS_COREMIDI
    MIDIClientRef client;
    MIDIPortRef in_port;
    MIDIEndpointRef virtual_dest;
#endif
} midi_state;

void init_midi(void);

/* Push a raw MIDI byte into the ACIA receive queue */
void midi_push_byte(uint8_t byte)
{
    if (!midi_state.initialized) {
        init_midi();
    }

    pthread_mutex_lock(&midi_state.lock);
    uint16_t next = (midi_state.head + 1) % MIDI_BUF_SIZE;
    if (next != midi_state.tail) {
        midi_state.buf[midi_state.head] = byte;
        midi_state.head = next;
    }
    pthread_mutex_unlock(&midi_state.lock);

    if (midi_acia != NULL) {
        acia_notify_input((void *)midi_acia);
    }
}

/* Helper to send a 3-byte MIDI message (e.g. Note On / Note Off) */
void midi_send_msg3(uint8_t status, uint8_t data1, uint8_t data2)
{
    midi_push_byte(status);
    midi_push_byte(data1 & 0x7F);
    midi_push_byte(data2 & 0x7F);
}

void midi_send_note_on(uint8_t channel, uint8_t note, uint8_t velocity)
{
    midi_send_msg3((uint8_t)(0x90 | (channel & 0x0F)), note, velocity);
}

void midi_send_note_off(uint8_t channel, uint8_t note, uint8_t velocity)
{
    midi_send_msg3((uint8_t)(0x80 | (channel & 0x0F)), note, velocity);
}

/* Callback invoked by acia.c when the 6850 MIDI ACIA is ready for the next byte */
static int midi_acia_get_char(void *dummy)
{
    (void)dummy;
    int ch = -1;

    pthread_mutex_lock(&midi_state.lock);
    if (midi_state.head != midi_state.tail) {
        ch = midi_state.buf[midi_state.tail];
        midi_state.tail = (midi_state.tail + 1) % MIDI_BUF_SIZE;
    }
    pthread_mutex_unlock(&midi_state.lock);

    return ch;
}

/* Callback invoked by acia.c when the 68000 transmits a byte to MIDI OUT ($FFFC06) */
static void midi_acia_put_char(void *dummy, char c)
{
    (void)dummy;
    /* Ready for future CoreMIDI OUT forwarding */
    (void)c;
}

#ifdef STONSYNTH_HAS_COREMIDI

static void coremidi_read_proc(const MIDIPacketList *pktlist, void *readProcRefCon, void *srcConnRefCon)
{
    (void)readProcRefCon;
    (void)srcConnRefCon;

    const MIDIPacket *packet = &pktlist->packet[0];
    for (UInt32 i = 0; i < pktlist->numPackets; i++) {
        for (UInt16 j = 0; j < packet->length; j++) {
            midi_push_byte(packet->data[j]);
        }
        packet = MIDIPacketNext(packet);
    }
}

static void coremidi_init(void)
{
    OSStatus err;

    err = MIDIClientCreate(CFSTR("STonSynth"), NULL, NULL, &midi_state.client);
    if (err != noErr) {
        fprintf(stderr, "STonSynth MIDI: MIDIClientCreate failed (%d)\n", (int)err);
        return;
    }

    /* 1. Virtual MIDI Destination: appears as "STonSynth MIDI In" in macOS DAWs/routers */
    err = MIDIDestinationCreate(midi_state.client, CFSTR("STonSynth MIDI In"),
                                coremidi_read_proc, NULL, &midi_state.virtual_dest);
    if (err != noErr) {
        fprintf(stderr, "STonSynth MIDI: MIDIDestinationCreate failed (%d)\n", (int)err);
    }

    /* 2. Input port automatically connected to all physical/external MIDI sources */
    err = MIDIInputPortCreate(midi_state.client, CFSTR("STonSynth Physical In"),
                              coremidi_read_proc, NULL, &midi_state.in_port);
    if (err == noErr) {
        ItemCount sources = MIDIGetNumberOfSources();
        for (ItemCount i = 0; i < sources; i++) {
            MIDIEndpointRef src = MIDIGetSource(i);
            if (src != 0) {
                MIDIPortConnectSource(midi_state.in_port, src, NULL);
            }
        }
    }
}

#endif /* STONSYNTH_HAS_COREMIDI */

/* ---------------------------------------------------------------------------
 * Diagnostics: list the CoreMIDI sources seen by the host.
 * Note: sources are AUTO-CONNECTED to the ring buffer by coremidi_init();
 * there is no "open" needed anymore (the old midi_coremidi.c direct YM
 * write path has been removed: MIDI must transit through the ACIA so the
 * 68000 program processes it).
 * ------------------------------------------------------------------------- */

int midi_source_count(void)
{
#ifdef STONSYNTH_HAS_COREMIDI
    return (int)MIDIGetNumberOfSources();
#else
    return 0;
#endif
}

const char *midi_source_name(int index)
{
#ifdef STONSYNTH_HAS_COREMIDI
    static char name_buf[128];
    ItemCount n = MIDIGetNumberOfSources();
    MIDIEndpointRef ep;
    CFStringRef name = NULL;

    if (index < 0 || (ItemCount)index >= n)
        return NULL;
    ep = MIDIGetSource((ItemCount)index);
    if (ep && MIDIObjectGetStringProperty(ep, kMIDIPropertyName, &name) == noErr && name) {
        Boolean ok = CFStringGetCString(name, name_buf, (CFIndex)sizeof(name_buf),
                                        kCFStringEncodingUTF8);
        CFRelease(name);
        if (ok)
            return name_buf;
    }
    snprintf(name_buf, sizeof(name_buf), "MIDI Source %d", index);
    return name_buf;
#else
    (void)index;
    return NULL;
#endif
}

void init_midi(void)
{
    if (midi_acia != NULL) {
        acia_set_input(midi_acia, midi_acia_get_char, NULL);
        acia_set_output(midi_acia, midi_acia_put_char, NULL);
    }

    if (midi_state.initialized) return;

    pthread_mutex_init(&midi_state.lock, NULL);
    midi_state.head = 0;
    midi_state.tail = 0;
    midi_state.initialized = 1;

    init_midi_fifo_from_env();

#ifdef STONSYNTH_HAS_COREMIDI
    coremidi_init();
#endif
}

/* ---------------------------------------------------------------------------
 * Test harness: raw MIDI byte injection through a named pipe (FIFO).
 *
 * If the environment variable STONSYNTH_MIDI_FIFO names a FIFO, a detached
 * thread reads raw MIDI bytes from it and pushes them into the ring buffer
 * (same path as CoreMIDI input). This lets automated tests drive the
 * emulated 68000 program without the interactive console, whose input is
 * only polled in bursts while the CPU runs (vtime pacing).
 *
 * The thread re-opens the FIFO after each EOF so a test can close and
 * reopen its writer end between phases.
 * ------------------------------------------------------------------------- */
#ifndef _WIN32
static void *midi_fifo_thread(void *arg)
{
    const char *path = (const char *)arg;
    uint8_t buf[256];

    for (;;) {
        int fd = open(path, O_RDONLY);
        if (fd < 0) {
            /* FIFO absente : on réessaie doucement plutôt que de mourir. */
            struct timespec ts = { 0, 100000000L };
            nanosleep(&ts, NULL);
            continue;
        }
        for (;;) {
            ssize_t n = read(fd, buf, sizeof(buf));
            if (n <= 0)
                break;              /* EOF : le writer a fermé, on rouvre */
            for (ssize_t i = 0; i < n; i++)
                midi_push_byte(buf[i]);
        }
        close(fd);
    }
    return NULL;
}
#endif

static void init_midi_fifo_from_env(void)
{
#ifndef _WIN32
    const char *path = getenv("STONSYNTH_MIDI_FIFO");
    if (path == NULL || path[0] == '\0')
        return;
    pthread_t th;
    if (pthread_create(&th, NULL, midi_fifo_thread, (void *)path) == 0)
        pthread_detach(th);
    else
        fprintf(stderr, "STonSynth MIDI: cannot start FIFO thread\n");
#endif
}
