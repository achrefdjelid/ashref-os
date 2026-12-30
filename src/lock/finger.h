#pragma once
#include <glib.h>
/* `say` shows a line on the lock screen; `open` ends the lock. */
void finger_begin(void (*say)(const char *text, gboolean wrong), void (*open)(void));
