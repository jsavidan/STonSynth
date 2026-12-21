/*
 * ui.c - user interface for STonC
 *
 * Part of STonC (C) 2000-2003 Laurent Vogel
 * Covered by the GPL version 2 or later; see COPYING for details
 */

#include <stdio.h>
#include <stdlib.h>
#ifndef _WIN32
# include <unistd.h>  /* for chdir */
#endif
#include <string.h>
#include <stdint.h>

#include "utils.h"
 
#include "emulc.h"
#include "vtime.h"

#include "hash.h"
#include "ui.h"
#include "vars.h"

#include "at2150.h"
#include "midi.h"


extern void midi_send_note_on(unsigned char channel, unsigned char note, unsigned char velocity);
extern void midi_send_note_off(unsigned char channel, unsigned char note, unsigned char velocity);
extern void midi_send_msg3(unsigned char status, unsigned char data1, unsigned char data2);


extern char *readline(void);
extern void add_history(void);

/*
 * ui_loop : the place where commands are read and executed.
 */

static Hash ui_commands = NULL;
static Hash ui_help_pages = NULL;

extern Term ui_term;

static void ui_parse_command(char *p);

static int ui_argc;
static char *ui_argv[64];
static char ui_argv_buf[2000];
static char ui_var_name[80];

static int expand_var(char **pp, char **qq, char *qmax)
{
  char *p = *pp;
  char *q = *qq;
  char *r = ui_var_name;
  char *rmax = ui_var_name + 80;
  char *s;
  p++;
  if(*p == '{') {
    p++;
    for(;;) {
      if(*p == 0) {
        ec_stderr("unterminated ${...} variable name\n");
        return 1;
      }
      if(*p == '}') {
        p++;
        goto name_end;
      }
      *r++ = *p++;
      if(r >= rmax) {
        ec_stderr("too long variable name\n");
        return 1;
      }
    }
  } else if(*p == '_' || (*p>='a' && *p<='z') || (*p>='A' && *p<='Z')) {
    for(;;) {
      if(*p == '_' || (*p>='a' && *p<='z') || (*p>='A' && *p<='Z') ||
          (*p>='0' && *p<='9')) {
        *r++ = *p++;
        if(r >= rmax) {
          ec_stderr("too long variable name\n");
          return 1;
        }
      } else {
        goto name_end;
      }
    }
  } else {
    if(*p != 0) {
      *r++ = *p++;
    }
  }
name_end:
  *r = 0;
  if(ui_var_name == r) {
    ec_stderr("null variable name\n");
    return 1;
  }
  s = get_var(ui_var_name);
  if(s == NULL) {
    /* no value */
    *pp = p;
    return 0;
  }
  r = s;
  for(;;) {
    if(*r == 0) {
      break;
    }
    *q++ = *r++;
    if(q >= qmax) {
      ec_stderr("ui_argv_buf overflow\n");
      return 1;
    }
  }
  *pp = p;
  *qq = q;
  return 0;
} 
    
static void ui_parse_command(char *p)
{
  char *q = ui_argv_buf;
  char *qmax = ui_argv_buf+2000;

  /* parse command into words */
  ui_argc = 0;
  for(;;) {
    while((*p == ' ') || (*p == '\t')) {
      p++;
    }
    if((*p == '#') || (*p == 0)) break;
    /* begin new word */
    ui_argv[ui_argc++] = q;
    for(;;) {
      if(*p == '\'') {
        p++;
        for(;;) {
          if(*p == 0) {
            ec_stderr("unterminated simple quote\n");
            ui_argc = 0;
            return;
          }
          if(*p == '\'') {
            p++;
            break;
          }
          *q++ = *p++;
          if(q >= qmax) {
            ec_stderr("ui_argv_buf overflow\n");
            ui_argc = 0;
            return;
          }
        }
        continue;
      }
      if(*p == '"') {
        p++;
        for(;;) {
          if(*p == 0) {
            ec_stderr("unterminated double quote\n");
            ui_argc = 0;
            return;
          }
          if(*p == '"') {
            p++;
            break;
          }
          if(*p == '\\') {
            p++;
            if(*p == 0) {
              ec_stderr("unterminated backslash escape\n");
              ui_argc = 0;
              return;   
            }
            if(*p == 'n') {
              *p = '\n';
            }
            *q++ = *p++;
            if(q >= qmax) {
              ec_stderr("ui_argv_buf overflow\n");
              ui_argc = 0;
              return;
            }
            continue;
          }
          if(*p == '$') {
            if(expand_var(&p, &q, qmax)) {
              ui_argc = 0;
              return;
            }
            continue;
          }
          *q++ = *p++;
          if(q >= qmax) {
            ec_stderr("ui_argv_buf overflow\n");
            ui_argc = 0;
            return;
          }
        }
        continue;
      }
      if(*p == '\\') {
        p++;
        if(*p == 0) {
          ec_stderr("unterminated backslash escape\n");
            ui_argc = 0;
          return;       
        }
        if(*p == 'n') {
          *p = '\n';
        }
        *q++ = *p++;
        if(q >= qmax) {
          ec_stderr("ui_argv_buf overflow\n");
          ui_argc = 0;
          return;
        }
        continue;
      }
      if((*p == ' ') || (*p == '\t') || (*p == 0)) {
        *q++ = 0;
        q++;
        if(q >= qmax) {
          ec_stderr("ui_argv_buf overflow\n");
          ui_argc = 0;
          return;
        }
        break;
      }
      if(*p == '$') {
        if(expand_var(&p, &q, qmax)) {
          ui_argc = 0;
          return;
        }
        continue;
      }
      *q++ = *p++;
      if(q >= qmax) {
        ec_stderr("ui_argv_buf overflow\n");
        ui_argc = 0;
        return;
      }
    }
  }
}

static void ui_quote(char *);

void ui_register_command(char *cmd, int (*func)(int,char**), char *help)
{
  /*
  ** ec_stderr("ui_register_command(\"%s\")\n", cmd);
  */

  if(ui_commands != NULL) {
    HashInsert(ui_commands, cmd, (void *)func);
    {
      void *f = HashLookup(ui_commands, cmd);
      if((int(*)(int,char**))f != func) {
        ec_stderr("command \"%s\" not in hash\n", cmd);
      }
      if(f == NULL) {
        ec_stderr("command \"%s\" has NULL function\n", cmd);
      }
    }
  } else {
    ec_fatal("ui_commands NULL when registering\n");
  }
  if(ui_help_pages != NULL) {
    HashInsert(ui_help_pages, cmd, (void *)help);
  } else {
    ec_fatal("ui_help_pages NULL when registering\n");
  }
}

void ui_register_help(char *topic, char *help)
{
  if(ui_help_pages != NULL) {
    HashInsert(ui_help_pages, topic, (void *)help);
  } else {
    ec_fatal("ui_help_pages NULL when registering\n");
  }
}

static void ui_show_hash_elem(char *w, void *o)
{
  ec_stderr("key \"%s\" : value 0x%08lx\n", w, (long)o);
}

void ui_test_hashes(void)
{
  HashForeach(ui_commands, ui_show_hash_elem);

}

static void ui_quote(char *w) 
{
  int c;
  ec_stderr("ui_quote : \"");
  while(*w) {
    c= *w++;
    if(c < 32 || c > 127) {
      ec_stderr("\\%c%c%c", ((c & 0700)>> 6) + '0', 
                ((c & 070) >> 3) + '0', 
                (c & 7) + '0');
    } else if (c == '\\' || c == '"') {
      ec_stderr("\\%c", c); 
    } else {
      ec_stderr("%c", c);
    }
  }
  ec_stderr("\"\n");
}

static void ui_show_topic(char *val, void *o)
{
  (void)o;
  ec_stderr("  %s\n", val);
}

void ui_cmd_help(int argc, char **argv)
{
  if(argc != 2) {
    ec_stderr("type help <page> to get more help on a command or a topic. Pages are :\n");
    HashForeach(ui_help_pages, ui_show_topic);
    /* TODO, display in columns, using a pager */
    return;
  } else {
    char *h = (char *) HashLookup(ui_help_pages, argv[1]);
    if(h == NULL) {
      ec_stderr("no help on topic \"%s\"\n", argv[1]);
    } else {
      /* TODO, pager */
      ec_stderr("%s\n\n",h);
    }
  } 
}

int ui_cmd_log(int argc, char **argv)
{
  if(argc == 2) {
    if(!strcmp("none", argv[1])) {
      ec_set_log_style(LOGNONE, NULL);
    } else if(!strcmp("stderr", argv[1])) {
      ec_set_log_style(LOGSTDERR, NULL);
    } else {
      goto fail;
    }
  } else if(argc == 3) {
    if(!strcmp("file", argv[1])) {
      ec_set_log_style(LOGFILE, argv[2]);
    } else if(!strcmp("both", argv[1])) {
      ec_set_log_style(LOGBOTH, argv[2]);
    } else {
      goto fail;
    }
  } else {
    goto fail;
  }
  return 0;
fail:
  ec_stderr("usage: log none, log stderr, log file <filename>, log both <filename>\n");
  return 1;
}

int ui_cmd_cd(int argc, char **argv)
{
  if(argc != 2) {
    ec_stderr("usage: cd <directory>\n");
    return 1;
  }
  chdir(argv[1]);
  return 0;
}

int ui_cmd_ls(int argc, char **argv)
{
  /* TODO, re-use rline completion */
  UNUSED(argc);
  UNUSED(argv);
  return 0;
}


int check_equal(char *w)
{
  char *a;

  a = w;
  if( (*a != '_') 
      && !((*a >= 'a') && (*a <= 'z')) 
      && !((*a >= 'A') && (*a <= 'Z'))) {
    return 0;
  }
  a++;  
  while(*a) {
    if(*a == '=') {
      *a++ = 0;
      if(ui_argc > 1) {
        ec_stderr("syntax: <variable>=<value>\n");
        return 0;
      }
      set_var(w, a);
      return 1;
    } 
    if( (*a != '_') 
        && !((*a >= 'a') && (*a <= 'z')) 
        && !((*a >= '0') && (*a <= '9')) 
        && !((*a >= 'A') && (*a <= 'Z'))) {
      return 0;
    }
    a++;
  }
  return 0;
}

void ui_do_command(char *p)
{
  char *w;
  ui_parse_command(p);
  if(ui_argc == 0)
    return;
  w = ui_argv[0];

  if(check_equal(w)) {
    return;
  }

  if(ui_commands != NULL) {
    void *func = HashLookup(ui_commands, w);
    if(func != NULL) {
      ((int(*)(int,char**))func)(ui_argc,ui_argv);
      return;
     }
  } else {
    ec_fatal("ui_commands NULL\n");
  }

/* some builtins - should be cleaned up a little bit */
  if(!strcmp(w, "hashes")) {
    ui_test_hashes();
  } else if(!strcmp(w, "assert")) {
    assert(0);
  } else if(!strcmp(w, "fatal")) {
    ec_fatal("fatal");
  } else if(!strcmp(w, "help")) {
    ui_cmd_help(ui_argc, ui_argv);
  } else if(!strcmp(w, "at2150test")) {
    ec_stderr("Playing AT2150A SVF sweep test...\n");
    at2150_audio_test();
#if defined(STONSYNTH_HAS_COREMIDI) && STONSYNTH_HAS_COREMIDI
  } else if(!strcmp(w, "midi")) {
    if(ui_argc < 2) {
      ec_stderr("usage: midi list\n");
      return;
    }
    if(!strcmp(ui_argv[1], "list")) {
      int n = midi_source_count();
      if(n <= 0) {
        ec_stderr("No CoreMIDI sources found\n");
        return;
      }
      ec_stderr("CoreMIDI sources (auto-connected to the STonSynth MIDI In ring buffer):\n");
      for(int i = 0; i < n; i++) {
        const char *name = midi_source_name(i);
        ec_stderr("  [%d] %s\n", i, name ? name : "?");
      }
    } else {
      ec_stderr("usage: midi list\n");
    }
#endif
    
  } else if(!strcmp(w, "at2150")) {
    if(ui_argc < 2) {
      ec_stderr("usage: at2150 status | reset | bypass | on [lp|bp|hp] | off | cutoff <0..127> | res <0..15> | vol <0..127> | mode <lp|bp|hp> | present on|off | pcm <file|off> | poke <offset> <val> | capenswitch <cutoff> <res> <vol> <off_at> <on_at> <fichier>\n");
      return;
    }
    if(!strcmp(ui_argv[1], "present")) {
      if(ui_argc < 3) {
        ec_stderr("usage: at2150 present on|off\n");
        return;
      }
      if(!strcmp(ui_argv[2], "on")) {
        at2150_present = 1;
        ec_stderr("AT2150A present on the independent MMIO window $FF8900 (YM ports $FF8800/$FF8802 unchanged, spec rev 0.2).\n");
      } else if(!strcmp(ui_argv[2], "off")) {
        at2150_present = 0;
        ec_stderr("Plain YM2149 mode: MMIO window $FF8900 reads 0 / writes ignored; YM ports unchanged.\n");
      } else {
        ec_stderr("usage: at2150 present on|off\n");
      }
    } else if(!strcmp(ui_argv[1], "status")) {
      uint16_t id     = at2150_read_w(0x00);
      uint16_t rev    = at2150_read_w(0x02);
      uint16_t ctrl   = at2150_read_w(0x04);
      uint16_t cutoff = at2150_read_w(0x06);
      uint16_t res    = at2150_read_w(0x08);
      uint16_t status = at2150_read_w(0x0A);
      uint16_t vol    = at2150_read_w(0x0C);
      int mode = (ctrl >> 1) & 0x03;
      const char *mname = (mode == 0) ? "LP" : (mode == 1) ? "BP" : (mode == 2) ? "HP" : "RSV";
      ec_stderr("AT2150A id=0x%02x rev=0x%02x en=%d active=%d clip=%d mode=%s cutoff=%u res=%u vol=%u\n",
                id, rev, ctrl & 1, status & 1, (status >> 1) & 1, mname, cutoff, res, vol);
    } else if(!strcmp(ui_argv[1], "cap")) {
      /* Capture PCM deterministe : « at2150 cap <lp|bp|hp|bypass> <cutoff>
       * <res> <vol> <fichier> ». Sert aux vecteurs de reference (spec 7.3). */
      if(ui_argc < 7) {
        ec_stderr("usage: at2150 cap <lp|bp|hp|bypass> <cutoff 0..127> <res 0..15> <vol 0..127> <fichier>\n");
        return;
      }
      int mode = -1;
      if(!strcmp(ui_argv[2], "lp")) mode = AT2150_MODE_LP;
      else if(!strcmp(ui_argv[2], "bp")) mode = AT2150_MODE_BP;
      else if(!strcmp(ui_argv[2], "hp")) mode = AT2150_MODE_HP;
      else if(!strcmp(ui_argv[2], "bypass")) mode = -2;
      if(mode == -1) {
        ec_stderr("unknown mode: %s (use lp|bp|hp|bypass)\n", ui_argv[2]);
        return;
      }
      int cutoff = atoi(ui_argv[3]), res = atoi(ui_argv[4]), vol = atoi(ui_argv[5]);
      const char *file = ui_argv[6];
      int rc;
      if(mode == -2)
        rc = at2150_capture_ymtest_raw(file, 0);
      else
        rc = at2150_capture_mode_raw(file, (uint8_t)mode, (uint8_t)cutoff,
                                     (uint8_t)res, (uint8_t)vol);
      if(rc != 0) {
        ec_stderr("error: capture failed for %s\n", file);
        return;
      }
      ec_stderr("Wrote %s (mode=%s cutoff=%d res=%d vol=%d)\n",
                file, ui_argv[2], cutoff, res, vol);
    } else if(!strcmp(ui_argv[1], "capshape")) {
      /* « at2150 capshape <forme 0..15> <fichier> » : capture bypass du
       * programme standard avec la forme d'enveloppe donnée (C5, spec 7.3). */
      if(ui_argc < 4) {
        ec_stderr("usage: at2150 capshape <forme 0..15> <fichier>\n");
        return;
      }
      int shape = atoi(ui_argv[2]);
      if(at2150_capture_shape_raw(ui_argv[3], (uint8_t)shape) != 0) {
        ec_stderr("error: capture failed for %s\n", ui_argv[3]);
        return;
      }
      ec_stderr("Wrote %s (envelope shape 0x%02X, bypass)\n", ui_argv[3], shape & 0x0f);
    } else if(!strcmp(ui_argv[1], "capswitch")) {
      /* « at2150 capswitch <cutoff> <res> <vol> <echantillon> <fichier> » :
       * capture filtree LP puis bascule HP a l'echantillon donne, SANS reset
       * des integrateurs (transition de MODE, C5, spec 4.4/7.3). */
      if(ui_argc < 7) {
        ec_stderr("usage: at2150 capswitch <cutoff 0..127> <res 0..15> <vol 0..127> <echantillon> <fichier>\n");
        return;
      }
      int cutoff = atoi(ui_argv[2]), res = atoi(ui_argv[3]), vol = atoi(ui_argv[4]);
      long sw = atol(ui_argv[5]);
      if(at2150_capture_modeswitch_raw(ui_argv[6], (uint8_t)cutoff, (uint8_t)res,
                                       (uint8_t)vol, sw) != 0) {
        ec_stderr("error: capture failed for %s\n", ui_argv[6]);
        return;
      }
      ec_stderr("Wrote %s (LP->HP at sample %ld, cutoff=%d res=%d vol=%d)\n",
                ui_argv[6], sw, cutoff, res, vol);
    } else if(!strcmp(ui_argv[1], "capenswitch")) {
      /* « at2150 capenswitch <cutoff> <res> <vol> <off_at> <on_at> <fichier> » :
       * capture filtrée LP du programme standard, EN coupé à l'échantillon
       * off_at (bypass) puis réarmé à on_at — vérifie le reset des
       * intégrateurs à la transition EN 0->1 (spec rev 0.2 section 3.4,
       * passe M1/M2-bis). */
      if(ui_argc < 8) {
        ec_stderr("usage: at2150 capenswitch <cutoff 0..127> <res 0..15> <vol 0..127> <off_at> <on_at> <fichier>\n");
        return;
      }
      int cutoff = atoi(ui_argv[2]), res = atoi(ui_argv[3]), vol = atoi(ui_argv[4]);
      long off_at = atol(ui_argv[5]), on_at = atol(ui_argv[6]);
      if(at2150_capture_enswitch_raw(ui_argv[7], (uint8_t)cutoff, (uint8_t)res,
                                     (uint8_t)vol, off_at, on_at) != 0) {
        ec_stderr("error: capture failed for %s\n", ui_argv[7]);
        return;
      }
      ec_stderr("Wrote %s (EN off at %ld, on at %ld, cutoff=%d res=%d vol=%d)\n",
                ui_argv[7], off_at, on_at, cutoff, res, vol);
    } else if(!strcmp(ui_argv[1], "poke")) {
      /* « at2150 poke <offset> <valeur> » : écriture brute via
       * at2150_write_w SANS clamp — infrastructure de test (passe M1/M2-bis)
       * pour vérifier que les écritures hors plage (128..255, spec 5.2/4.10)
       * sont ignorées et que ID/REV/STATUS sont en lecture seule. */
      if(ui_argc < 4) {
        ec_stderr("usage: at2150 poke <offset 0x00..0x13> <valeur 0..255>\n");
        return;
      }
      unsigned long off = strtoul(ui_argv[2], NULL, 0);
      unsigned long val = strtoul(ui_argv[3], NULL, 0);
      at2150_write_w((uint32_t)off, (uint16_t)val);
      ec_stderr("AT2150A poke off=0x%02lx val=0x%02lx readback=0x%04x\n",
                off, val, (unsigned int)at2150_read_w((uint32_t)off));
    } else if(!strcmp(ui_argv[1], "matrix")) {
      if(at2150_capture_ymtest_raw("ref_ym.raw", 0) != 0 ||
         at2150_capture_ymtest_raw("bypass_at2150.raw", 0) != 0 ||
         at2150_capture_mode_raw("lp_at2150.raw", AT2150_MODE_LP, 70, 12, 64) != 0 ||
         at2150_capture_mode_raw("bp_at2150.raw", AT2150_MODE_BP, 70, 12, 64) != 0 ||
         at2150_capture_mode_raw("hp_at2150.raw", AT2150_MODE_HP, 70, 12, 64) != 0) {
        ec_stderr("error: failed to write AT2150 matrix dumps\n");
        return;
      }
      ec_stderr("Wrote ref, bypass, lp, bp and hp dumps\n");
    } else if(!strcmp(ui_argv[1], "refdump")) {
      if(at2150_capture_ymtest_raw("ref_ym.raw", 0) != 0) {
        ec_stderr("error: failed to write ref_ym.raw\n");
        return;
      }
      if(at2150_capture_ymtest_raw("bypass_at2150.raw", 0) != 0) {
        ec_stderr("error: failed to write bypass_at2150.raw\n");
        return;
      }
      if(at2150_capture_ymtest_raw("lp_at2150.raw", 1) != 0) {
        ec_stderr("error: failed to write lp_at2150.raw\n");
        return;
      }
      ec_stderr("Wrote ref_ym.raw, bypass_at2150.raw and lp_at2150.raw\n");
    } else if(!strcmp(ui_argv[1], "reset")) {
      at2150_reset();
      ec_stderr("AT2150A reset (bypass active).\n");
    } else if(!strcmp(ui_argv[1], "bypass") || !strcmp(ui_argv[1], "off")) {
      uint16_t ctrl = at2150_read_w(0x04) & ~0x01;
      at2150_write_w(0x04, ctrl);
      ec_stderr("AT2150A bypass enabled.\n");
    } else if(!strcmp(ui_argv[1], "on")) {
      uint16_t ctrl = at2150_read_w(0x04);
      if(ui_argc >= 3) {
        int mode = -1;
        if(!strcmp(ui_argv[2], "lp")) mode = 0;
        else if(!strcmp(ui_argv[2], "bp")) mode = 1;
        else if(!strcmp(ui_argv[2], "hp")) mode = 2;
        if(mode < 0) {
          ec_stderr("unknown mode: %s (use lp|bp|hp)\n", ui_argv[2]);
          return;
        }
        ctrl = (ctrl & ~0x06) | (uint16_t)(mode << 1);
      }
      ctrl |= 0x01;
      at2150_write_w(0x04, ctrl);
      {
        uint16_t c = at2150_read_w(0x04);
        uint16_t cut = at2150_read_w(0x06);
        int m = (c >> 1) & 0x03;
        const char *mn = (m == 0) ? "LP" : (m == 1) ? "BP" : (m == 2) ? "HP" : "RSV";
        ec_stderr("AT2150A filter enabled: mode=%s cutoff=%u res=%u vol=%u\n",
                  mn, (unsigned)cut, (unsigned)at2150_read_w(0x08),
                  (unsigned)at2150_read_w(0x0C));
        if (cut == 0) {
          ec_stderr("warning: cutoff=0 = 40 Hz, quasi-silence en LP — "
                    "utilisez « at2150 cutoff <0..127> » ou le CC74\n");
        }
      }
    } else if(!strcmp(ui_argv[1], "pcm")) {
      if(ui_argc >= 3 && strcmp(ui_argv[2], "off")) {
        at2150_pcm_dump_start(ui_argv[2]);
      } else {
        at2150_pcm_dump_stop();
      }
    } else if(!strcmp(ui_argv[1], "mode")) {
      if(ui_argc < 3) {
        ec_stderr("usage: at2150 mode lp|bp|hp\n");
        return;
      }
      int mode = -1;
      if(!strcmp(ui_argv[2], "lp")) mode = 0;
      else if(!strcmp(ui_argv[2], "bp")) mode = 1;
      else if(!strcmp(ui_argv[2], "hp")) mode = 2;
      if(mode < 0) {
        ec_stderr("unknown mode: %s (use lp|bp|hp)\n", ui_argv[2]);
        return;
      }
      uint16_t ctrl = (at2150_read_w(0x04) & ~0x06) | (uint16_t)(mode << 1);
      at2150_write_w(0x04, ctrl);
      ec_stderr("AT2150A mode set to %s.\n", ui_argv[2]);
    } else if(!strcmp(ui_argv[1], "cutoff")) {
      if(ui_argc < 3) {
        ec_stderr("usage: at2150 cutoff <0..127>\n");
        return;
      }
      int val = atoi(ui_argv[2]);
      if(val < 0) val = 0;
      if(val > 127) val = 127;
      at2150_write_w(0x06, (uint16_t)val);
      ec_stderr("AT2150A cutoff=%d\n", val);
    } else if(!strcmp(ui_argv[1], "res")) {
      if(ui_argc < 3) {
        ec_stderr("usage: at2150 res <0..15>\n");
        return;
      }
      int val = atoi(ui_argv[2]);
      if(val < 0) val = 0;
      if(val > 15) val = 15;
      at2150_write_w(0x08, (uint16_t)val);
      ec_stderr("AT2150A resonance=%d\n", val);
    } else if(!strcmp(ui_argv[1], "vol") || !strcmp(ui_argv[1], "volume")) {
      if(ui_argc < 3) {
        ec_stderr("usage: at2150 vol <0..127>  (64=unity, 0=silence, 127≈+6dB)\n");
        return;
      }
      int val = atoi(ui_argv[2]);
      if(val < 0) val = 0;
      if(val > 127) val = 127;
      at2150_write_w(0x0C, (uint16_t)val);
      ec_stderr("AT2150A volume=%d (gain=%.3f)\n", val, (double)val / 64.0);
    } else {
      ec_stderr("unknown at2150 subcommand: %s\n", ui_argv[1]);
    }
  } else if(!strcmp(w, "ymtest")) {
    ec_stderr("Playing YM2149 test arpeggio...\n");
    ym_audio_test();
  } else if(!strcmp(w, "ymbaseline")) {
    /* Test deterministe de la baseline YM2149 normative (spec rev 0.2
     * section 3.6) : divideurs tone/bruit/enveloppe + 16 formes. */
    ym_baseline_test();
  } else if(!strcmp(w, "midinote")) {
    if(ui_argc < 3) {
      ec_stderr("usage: midinote on|off <note 0..127> [vel 0..127] [ch 1..16]\n");
      return;
    }
    int note = atoi(ui_argv[2]) & 0x7F;
    int vel  = (ui_argc >= 4) ? (atoi(ui_argv[3]) & 0x7F) : 100;
    int ch   = (ui_argc >= 5) ? ((atoi(ui_argv[4]) - 1) & 0x0F) : 0;
    if(!strcmp(ui_argv[1], "on")) {
      midi_send_note_on((unsigned char)ch, (unsigned char)note, (unsigned char)vel);
      ec_stderr("MIDI Note ON: ch=%d note=%d vel=%d\n", ch + 1, note, vel);
    } else if(!strcmp(ui_argv[1], "off")) {
      midi_send_note_off((unsigned char)ch, (unsigned char)note, (unsigned char)vel);
      ec_stderr("MIDI Note OFF: ch=%d note=%d vel=%d\n", ch + 1, note, vel);
    } else {
      ec_stderr("usage: midinote on|off <note 0..127> [vel 0..127] [ch 1..16]\n");
    }
  } else if(!strcmp(w, "midicc")) {
    if(ui_argc < 3) {
      ec_stderr("usage: midicc <cc 0..127> <value 0..127> [ch 1..16]\n");
      return;
    }
    int cc  = atoi(ui_argv[1]) & 0x7F;
    int val = atoi(ui_argv[2]) & 0x7F;
    int ch  = (ui_argc >= 4) ? ((atoi(ui_argv[3]) - 1) & 0x0F) : 0;
    midi_send_msg3((unsigned char)(0xB0 | ch), (unsigned char)cc, (unsigned char)val);
    ec_stderr("MIDI CC: ch=%d cc=%d val=%d\n", ch + 1, cc, val);
  } else if(!strcmp(w, "ymdump")) {
    ym_dump_state();
  } else if(!strcmp(w, "set")) {
    if(ui_argc != 3) {
      ec_stderr("usage: set <variable> <value>\n");
      return;
    }
    set_var(ui_argv[1], ui_argv[2]);
  } else if(!strcmp(w, "unset")) {
    if(ui_argc != 2) {
      ec_stderr("usage: unset <variable>\n");
      return;
    }
    unset_var(ui_argv[1]);
  } else if((!strcmp(w, ".")) || (!strcmp(w, "include"))) {
    if(ui_argc != 2) {
      ec_stderr("usage: %s <file>\n", w);
      return;
    }
    ui_config_file(ui_argv[1]);
  } else if(!strcmp(w, "attr")) {
    te_output_string(ui_term, "\033[mnormal\n");
    te_output_string(ui_term, "\033[1mbold\033[m\n");
    te_output_string(ui_term, "\033[4munderline\033[m\n");
    te_output_string(ui_term, "\033[1m\033[4mbold underline\033[m\n");
    te_output_string(ui_term, "\033[7mreverse\033[m\n");
    te_output_string(ui_term, "\033[7m\033[1mreverse bold\033[m\n");
    te_output_string(ui_term, "\033[7m\033[4mreverse underline\033[m\n");
    te_output_string(ui_term, "\033[7m\033[1m\033[4mreverse bold underline\033[m\n");
  } else if(!strcmp(w, "echo")) {
    int i;
    for(i = 1 ; i < ui_argc ; i++) {
      if(i != 1) {
        te_output_char(ui_term, ' ');
      }
      te_output_string(ui_term, ui_argv[i]);
    }
    te_output_string(ui_term, "\n");
  } else {
    ec_stderr("unknown command : \"%s\"\n", w);
  }
}
  

 
static void do_config_file(FILE *f)
{
  char buf[200], *p;
  int at_eof = 0;
  for(;;) {
#if 0
    p = fgets(buf, 200, f);
#else
    {
      char *q = buf;
      int i = 200;
      int c;
      for(i = 0 ; i < 199 ; i++) {
        c = getc(f);
        if(c == EOF) {
          at_eof = 1;
          *q = 0;
          break;
        }
        if((c == 10) || (c == 13)) {
          *q = 0;
          break;
        }
        *q++ = c;
      }
      *q = 0;
      p = buf;
      if(q == p)
        p = NULL;
    }
#endif
    if(p == NULL) {
      if(at_eof) break;
      continue;
    }
    while((*p == ' ') || (*p == '\t')) {
      p++;
    }
    if(*p == '#') continue;
    ui_do_command(p);
  }
}

void ui_config_file(char *fname)
{
  FILE *f ;
  f = fopen(fname, "r");
  if(f == NULL) {
    ec_stderr("cannot open file %s\n", fname);
    return;
  }
  do_config_file(f);
  fclose(f);
}

int ui_try_startup_file(char *fname)
{
  FILE *f ;
  f = fopen(fname, "r");
  if(f == NULL) {
    return 0;
  }
  ec_stderr("reading startup file %s\n", fname);
  do_config_file(f);
  fclose(f);
  return 1;
}

/*
 * init_ui : initialize the user interface AND the machine.
 */
 
void init_ui(void)
{
        /* initialize the virtual terminal environment */
#if 0
  ec_stderr("init_ui()\n");
#endif
  ui_commands = HashNew(50);
  if(ui_commands == NULL) {
    ec_fatal("could not allocate ui_commands hash\n"); 
    return;
  }
  ui_help_pages = HashNew(50);
  if(ui_help_pages == NULL)  {
    ec_fatal("could not allocate ui_help_pages hash\n"); 
    return;
  }
  ui_register_command("log", ui_cmd_log, 
    "sets the file to which all error messages get logged (default none)");
  ui_register_command("cd", ui_cmd_cd, 
    "change working directory");
  ui_register_command("ls", ui_cmd_ls, 
    "list files");
  ui_register_command("dir", ui_cmd_ls, 
    "list files");
  var_init();
  
}

void kill_ui(void)
{

}

void ui_welcome(char *msg)
{
  /*  te_output_string(ui_term, "\033[H\033[J"); */
  te_output_string(ui_term, msg);
}


