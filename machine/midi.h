/* 
 * midi.h - midi serial port
 *
 * part of STonC (C) 1998-2004 Laurent Vogel
 * Covered by the GPL version 2 or later; see COPYING for details
 */

#ifndef MIDI_H
#define MIDI_H

extern void init_midi(void);

/* Diagnostics: CoreMIDI sources visible to the host (auto-connected to the
 * MIDI ring buffer by init_midi()). */
extern int midi_source_count(void);
extern const char *midi_source_name(int index);

#endif /* MIDI_H */
