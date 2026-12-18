#ifndef STONSYNTH_AT2150_MIDI_H
#define STONSYNTH_AT2150_MIDI_H

#ifdef __cplusplus
extern "C" {
#endif

int         at2150_midi_count(void);
const char *at2150_midi_name(int index);
int         at2150_midi_open_source(int index);
void        at2150_midi_close(void);

#ifdef __cplusplus
}
#endif

#endif /* STONSYNTH_AT2150_MIDI_H */

