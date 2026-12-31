/* The lock screen's scene: the time as glass, and under it whatever plays, in whichever application: its cover, a card with the song, how much of it
   is left and the keys, and beside them the words. The colours of the cover are the light behind everything.

   The graphics chip puts it together ("the chip" below): with the processor alone a picture of a whole display takes 40 ms. Where there
   is no chip, cairo draws the same scene.

   A module of gtklock 4.0. It never touches the password: its keys take no focus, so whatever is typed goes to the field. If it should ever
   fail, the compositor keeps the screen locked and lock-run starts the lock screen again without it. */
#include <pthread.h>
#include <signal.h>
#include <unistd.h>
#include <gtk/gtk.h>
#include <gio/gio.h>
#include <epoxy/gl.h>
#include <glib/gstdio.h>
#include <math.h>
#include <string.h>
#include "finger.h"

struct Window {
	GdkMonitor *monitor;
	GtkWidget *window, *overlay, *window_box, *body_revealer, *body_grid, *input_label, *input_field, *message_revealer, *message_scrolled_window, *message_box,
		*unlock_button, *error_label, *warning_label, *info_box, *time_box, *clock_label, *date_label;
	void *module_data[];
};
struct GtkLock;

const guint module_major_version = 4, module_minor_version = 0;

#define PREFIX "org.mpris.MediaPlayer2"
#define PLAYER "org.mpris.MediaPlayer2.Player"
#define AT "/org/mpris/MediaPlayer2"
#define PROPS "org.freedesktop.DBus.Properties"
/* the card under the cover: the song, its line with the time that has gone and that is left, the keys, how loud it is */
enum { TOP = 168, BAR_W = 330, BAR_H = 130, GAP = 12, LINE_X = 56, LINE_W = BAR_W - 2 * LINE_X, LINE_Y = 66, KEYS_Y = 101, LOUD_X = 44, LOUD_W = 42 };
enum { SIDE = 330, PILL_W = 176, PILL_H = 30, WORDS = 480, SOFT_W = 192, SOFT_H = 120, MOST_LINES = 2000 };
enum { KEY_BACK, KEY_PLAY, KEY_NEXT, KEY_WORDS, KEYS, HOT_BAR, HOT_LOUD, HOT_HUSH, HOT_COVER, HOT_NONE };

typedef struct { double at; char *text; } Line;
typedef struct { double at, speed; } Run;
typedef struct { GLuint id; int w, h; double drawn; } Sheet;            /* something drawn by cairo, held by the chip: its size in dots, and how large it was drawn */
typedef struct { double length, dots; int hot, volume, bar, left; guint song; char held, runs, wordy, muted, loud, keys; } Said;    /* all that changes what is written on the bar */

typedef struct {                                   /* one for each display */
	struct Window *win;
	GtkWidget *back;
	Run open, side, seen, glide, sung, loud;       /* how far the light of the cover has come, and the words, and the player; where the page of words stands, and its light */
	guint tick, own;
	gint64 last;
	cairo_surface_t *wall, *mist;
	int wall_w, wall_h, hot;
	double light;                                  /* of the picture behind, 0 to 1 */
	double px, py;                                 /* where the pointer is */
	gboolean held;
	int pulls;                                     /* the line the hand holds: of the song, or of the volume */
	GPtrArray *page;
	GArray *tops;
	double wide;
	cairo_surface_t *kept;                         /* the password's part as it was drawn last */
	gboolean stale, mine;                          /* stale: something in it has changed since; mine: only the scene asks to be drawn */
	/* the chip */
	gboolean chip;
	GLuint program, points, wall_id, mist_id, shade_id, cover_id[2], soft_id[2];      /* of this song, and of the last one */
	int soft_w[2], soft_h[2];
	guint art;                                     /* the cover it holds */
	Sheet date, time, bar, pill;
	Said said, pill_said;
	char *now;                                     /* the date and the time that are drawn */
	GPtrArray *rows;                               /* a sheet for every line of the words */
	GArray *gone;                                  /* textures nobody needs any more */
} View;

static struct {
	int id;
	GDBusConnection *bus;
	GPtrArray *views;
	guint round, wait, clock, asked;
	/* what plays */
	char *name, *title, *by, *album, *art, *url, *track;
	gboolean there, runs, can_next, can_previous, can_seek;
	double length, position;
	gint64 since;
	GArray *lines;
	gboolean timed;
	int sung, told;
	guint song, sought;                            /* which song it is, and the last one whose words were looked for */
	gboolean seeking;
	cairo_surface_t *cover, *soft, *old_soft, *shade;
	double mix;
	guint art_id;
	int dots_w, dots_h;                            /* of the largest display */
	/* how it is shown */
	gboolean shown, wordy;                         /* shown: its cover is there, or has been waited for long enough; wordy: the words are wanted */
	guint patience;
	enum { NO, SEEKING, BY_HAND } sure;            /* the words keep their place although there are none yet: they are looked for, or were asked for by hand, and then it is said that there are none */
	/* how loud it is: -1 as long as nobody knows */
	int volume, wanted;
	gboolean muted, asking, loud, hushing;             /* hushing: the sound is still to be turned off or on */
	guint quiet;
	double wheel;
} S;

static void refresh(void);
static void move(void);
static void new_page(void);
static void ask_words(void);
static void ask_volume(const char *what);
static void show(void);

/* -- small helpers */
/* Whether the words stand beside the cover: by themselves, as soon as there are any. */
static gboolean beside(void) { return S.there && S.wordy && (S.lines->len || S.sure); }
static gboolean pulled(int line) { for(guint i = 0; i < S.views->len; i++) if(((View *)g_ptr_array_index(S.views, i))->pulls == line) return TRUE; return FALSE; }
static double seconds(void) { return S.position + (S.runs ? (g_get_monotonic_time() - S.since) / 1e6 : 0); }

static char *clock_text(double s) { int n = MAX(0, (int)(s + 0.05)); return g_strdup_printf("%d:%02d", n / 60, n % 60); }

static void round_box(cairo_t *cr, double x, double y, double w, double h, double r) {
	cairo_new_sub_path(cr);
	cairo_arc(cr, x + w - r, y + r, r, -G_PI_2, 0);
	cairo_arc(cr, x + w - r, y + h - r, r, 0, G_PI_2);
	cairo_arc(cr, x + r, y + h - r, r, G_PI_2, G_PI);
	cairo_arc(cr, x + r, y + r, r, G_PI, 1.5 * G_PI);
	cairo_close_path(cr);
}

static void line_free(gpointer p) { g_free(((Line *)p)->text); }

static void read_words(const char *text) {
	g_array_set_size(S.lines, 0);
	S.timed = FALSE;
	S.sung = -1;
	if(!text || !*text) return;
	char **rows = g_strsplit(text, "\n", MOST_LINES);
	for(char **r = rows; *r; r++) {
		int m = 0, used = 0;
		double s = 0;
		char *t = g_strstrip(*r);
		Line l = { -1, NULL };
		if(t[0] == '[' && g_ascii_isdigit(t[1])) {
			char *end = NULL;
			m = (int)g_ascii_strtoll(t + 1, &end, 10);
			if(end && *end == ':') {
				s = g_ascii_strtod(end + 1, &end);
				if(end && *end == ']') used = (int)(end + 1 - t);
			}
		}
		if(used) { l.at = m * 60 + s; S.timed = TRUE; }
		l.text = g_strdup(g_strstrip(t + used));
		g_array_append_val(S.lines, l);
	}
	g_strfreev(rows);
}

static int line_now(void) {
	int found = -1;
	double now = seconds() + 0.15;
	if(S.timed) for(guint i = 0; i < S.lines->len && g_array_index(S.lines, Line, i).at <= now; i++) found = (int)i;
	return found;
}

/* -- the cover, read by a thread */
typedef struct { cairo_surface_t *cover, *soft; } Art;

static void art_free(gpointer p) {
	Art *a = p;
	if(a->cover) cairo_surface_destroy(a->cover);
	if(a->soft) cairo_surface_destroy(a->soft);
	g_free(a);
}

static void blur(cairo_surface_t *s, int r, int times) {
	int w = cairo_image_surface_get_width(s), h = cairo_image_surface_get_height(s), stride = cairo_image_surface_get_stride(s);
	unsigned char *d = cairo_image_surface_get_data(s), *line = g_malloc(4 * (size_t)MAX(w, h));
	cairo_surface_flush(s);
	while(times--) for(int way = 0; way < 2; way++) {
		int n = way ? h : w, m = way ? w : h, step = way ? stride : 4, next = way ? 4 : stride;
		for(int k = 0; k < m; k++) {
			unsigned char *p = d + k * next;
			for(int c = 0; c < 4; c++) {
				int sum = 0;
				for(int i = -r; i <= r; i++) sum += p[CLAMP(i, 0, n - 1) * step + c];
				for(int i = 0; i < n; i++) {
					line[i] = (unsigned char)(sum / (2 * r + 1));
					sum += p[MIN(i + r + 1, n - 1) * step + c] - p[MAX(i - r, 0) * step + c];
				}
				for(int i = 0; i < n; i++) p[i * step + c] = line[i];
			}
		}
	}
	cairo_surface_mark_dirty(s);
	g_free(line);
}

static double brightness(cairo_surface_t *s) {
	double sum = 0;
	int n = 0, w = cairo_image_surface_get_width(s), h = cairo_image_surface_get_height(s), stride = cairo_image_surface_get_stride(s);
	cairo_surface_flush(s);
	unsigned char *d = cairo_image_surface_get_data(s);
	for(int y = 0; y < h; y += 4) for(int x = 0; x < w; x += 4, n++) { unsigned char *q = d + y * stride + x * 4; sum += 0.11 * q[0] + 0.59 * q[1] + 0.30 * q[2]; }
	return n ? sum / 255 / n : 0;
}

static void art_work(GTask *task, gpointer src, gpointer data, GCancellable *c) {
	(void)src; (void)c;
	const int dots = SIDE * 2;
	GStatBuf st;
	int w = 0, h = 0;
	if(g_stat(data, &st) || st.st_size > 20000000 || !gdk_pixbuf_get_file_info(data, &w, &h) || w < 1 || h < 1 || w > 12000 || h > 12000 || MAX(w, h) > 8 * MIN(w, h)) {       /* one like a thread would be gigabytes, at the width that is needed */
		g_task_return_pointer(task, NULL, NULL);
		return;
	}
	double k = MAX((double)dots / w, (double)dots / h);
	GdkPixbuf *p = gdk_pixbuf_new_from_file_at_scale(data, MAX(1, (int)ceil(w * k)), MAX(1, (int)ceil(h * k)), FALSE, NULL);
	if(!p) { g_task_return_pointer(task, NULL, NULL); return; }
	Art *a = g_new0(Art, 1);
	a->cover = cairo_image_surface_create(CAIRO_FORMAT_RGB24, dots, dots);
	cairo_t *cr = cairo_create(a->cover);
	gdk_cairo_set_source_pixbuf(cr, p, (dots - gdk_pixbuf_get_width(p)) / 2.0, (dots - gdk_pixbuf_get_height(p)) / 2.0);
	cairo_paint(cr);
	cairo_destroy(cr);
	cairo_surface_t *low = cairo_image_surface_create(CAIRO_FORMAT_RGB24, SOFT_W, SOFT_H);
	cr = cairo_create(low);
	double f = (double)SOFT_W / dots;
	cairo_translate(cr, 0, (SOFT_H - SOFT_W) / 2.0);
	cairo_scale(cr, f, f);
	cairo_set_source_surface(cr, a->cover, 0, 0);
	cairo_pattern_set_filter(cairo_get_source(cr), CAIRO_FILTER_BEST);
	cairo_paint(cr);
	cairo_destroy(cr);
	blur(low, 4, 3);
	double light = brightness(low);
	unsigned char *d = cairo_image_surface_get_data(low);
	int stride = cairo_image_surface_get_stride(low);
	for(int y = 0; y < SOFT_H; y++) for(int x = 0; x < SOFT_W; x++) {       /* fine patterns go grey when they are blurred: the colour comes back */
		unsigned char *q = d + y * stride + x * 4;
		double grey = 0.11 * q[0] + 0.59 * q[1] + 0.30 * q[2];
		for(int c = 0; c < 3; c++) q[c] = (unsigned char)CLAMP(grey + (q[c] - grey) * 1.75, 0, 255);
	}
	cairo_surface_mark_dirty(low);
	/* as large as the display, once and here: scaled up anew it would cost a halt in every frame */
	int bw = S.dots_w, bh = S.dots_h;
	a->soft = cairo_image_surface_create(CAIRO_FORMAT_RGB24, bw, bh);
	cr = cairo_create(a->soft);
	cairo_save(cr);
	double big = MAX((double)bw / SOFT_W, (double)bh / SOFT_H);
	cairo_translate(cr, (bw - SOFT_W * big) / 2, (bh - SOFT_H * big) / 2);
	cairo_scale(cr, big, big);
	cairo_set_source_surface(cr, low, 0, 0);
	cairo_pattern_set_filter(cairo_get_source(cr), CAIRO_FILTER_BILINEAR);
	cairo_pattern_set_extend(cairo_get_source(cr), CAIRO_EXTEND_PAD);
	cairo_paint(cr);
	cairo_restore(cr);
	cairo_surface_destroy(low);
	cairo_pattern_t *g = cairo_pattern_create_linear(0, 0, 0, bh);      /* dark enough for white words, and no darker */
	double shade = CLAMP(0.10 + 0.62 * light, 0.12, 0.60);
	cairo_pattern_add_color_stop_rgba(g, 0, 0.02, 0.03, 0.06, MIN(0.8, shade + 0.22));
	cairo_pattern_add_color_stop_rgba(g, 0.35, 0.02, 0.03, 0.06, shade);
	cairo_pattern_add_color_stop_rgba(g, 0.70, 0.02, 0.03, 0.06, shade);
	cairo_pattern_add_color_stop_rgba(g, 1, 0.02, 0.03, 0.06, MIN(0.8, shade + 0.24));
	cairo_set_source(cr, g);
	cairo_paint(cr);
	cairo_pattern_destroy(g);
	cairo_destroy(cr);
	g_object_unref(p);
	g_task_return_pointer(task, a, art_free);
}

static void art_there(GObject *src, GAsyncResult *res, gpointer data) {
	(void)src; (void)data;
	const char *path = g_task_get_task_data(G_TASK(res));
	Art *a = g_task_propagate_pointer(G_TASK(res), NULL);
	if(g_strcmp0(path, S.art)) { if(a) art_free(a); return; }      /* another song has begun */
	if(S.cover) cairo_surface_destroy(S.cover);
	if(S.old_soft) cairo_surface_destroy(S.old_soft);
	S.old_soft = S.soft;
	S.cover = a ? a->cover : NULL;
	S.soft = a ? a->soft : NULL;
	S.mix = 0;
	S.art_id++;
	g_free(a);
	refresh();
	if(S.cover || !S.url) show();
	move();
}

static void take_art(const char *path) {
	if(!g_strcmp0(path ? path : "", S.art)) {
		if(!path && !S.url) show();                    /* no cover, as before: nothing to wait for, and nothing changes */
		return;
	}
	g_free(S.art);
	S.art = g_strdup(path);
	S.dots_w = 2 * SOFT_W;                             /* the chip makes it as large as the display by itself */
	S.dots_h = 2 * SOFT_H;
	for(guint i = 0; i < S.views->len; i++) {
		if(((View *)g_ptr_array_index(S.views, i))->chip) continue;
		GtkWidget *b = ((View *)g_ptr_array_index(S.views, i))->back;
		int k = gtk_widget_get_scale_factor(b), w = gtk_widget_get_allocated_width(b) * k, h = gtk_widget_get_allocated_height(b) * k;
		if(w > 200 && w <= 8192 && h <= 8192 && (w * (gint64)h > S.dots_w * (gint64)S.dots_h)) { S.dots_w = w; S.dots_h = h; }
	}
	GTask *t = g_task_new(NULL, NULL, art_there, NULL);
	g_task_set_task_data(t, g_strdup(path ? path : ""), g_free);
	if(path) g_task_run_in_thread(t, art_work);
	else { g_free(S.art); S.art = g_strdup(""); g_task_return_pointer(t, NULL, NULL); }
	g_object_unref(t);
}

/* A cover on the internet is fetched by the desktop, which keeps it: the lock screen itself never goes there. */
static void fetched(GObject *src, GAsyncResult *res, gpointer data) {
	GVariant *v = g_dbus_connection_call_finish(G_DBUS_CONNECTION(src), res, NULL);
	const char *path = "";
	if(v) g_variant_get(v, "(&s)", &path);
	if(!g_strcmp0(data, S.url)) take_art(*path ? path : NULL);       /* else another song has begun */
	if(v) g_variant_unref(v);
	g_free(data);
}

static void fetch(const char *url) {
	g_dbus_connection_call(S.bus, "org.ashrefos.Shell", "/org/ashrefos/Shell", "org.ashrefos.Shell", "Cover", g_variant_new("(s)", url), G_VARIANT_TYPE("(s)"), G_DBUS_CALL_FLAGS_NO_AUTO_START, 20000, NULL,
	                       fetched, g_strdup(url));
}

/* -- the players, over the user's own bus */
typedef struct { guint round, left; char *best; GVariant *props; int rank; } Look;

static void look(void);

static void press(const char *method, GVariant *args) {
	if(S.bus && S.name) g_dbus_connection_call(S.bus, S.name, AT, PLAYER, method, args, NULL, G_DBUS_CALL_FLAGS_NO_AUTO_START, 1500, NULL, NULL, NULL);
	else if(args) g_variant_unref(g_variant_ref_sink(args));
}

static void position_there(GObject *src, GAsyncResult *res, gpointer data) {
	GVariant *v = g_dbus_connection_call_finish(G_DBUS_CONNECTION(src), res, NULL), *in = NULL;
	if(!v) return;
	if(GPOINTER_TO_UINT(data) == S.round && !pulled(HOT_BAR)) {
		g_variant_get(v, "(v)", &in);
		if(g_variant_is_of_type(in, G_VARIANT_TYPE_INT64)) { S.position = g_variant_get_int64(in) / 1e6; S.since = g_get_monotonic_time(); }
		g_variant_unref(in);
		refresh();
	}
	g_variant_unref(v);
}

static void ask_position(void) {
	if(S.there && S.length > 1) g_dbus_connection_call(S.bus, S.name, AT, PROPS, "Get", g_variant_new("(ss)", PLAYER, "Position"), G_VARIANT_TYPE("(v)"), G_DBUS_CALL_FLAGS_NO_AUTO_START, 1500, NULL, position_there, GUINT_TO_POINTER(S.round));
}

static char *text_of(GVariant *dict, const char *key) {
	const char *s = NULL;
	return dict && g_variant_lookup(dict, key, "&s", &s) && *s ? g_strdup(s) : NULL;
}

/* The player comes with its cover, not before it. One that is slow is not waited for longer than half a second. */
static void show(void) {
	if(S.patience) { g_source_remove(S.patience); S.patience = 0; }
	if(S.there && !S.shown) { S.shown = TRUE; move(); }
}
static gboolean waited(gpointer data) { (void)data; S.patience = 0; show(); return G_SOURCE_REMOVE; }

static void take(Look *l) {
	gboolean was = S.there;
	g_clear_pointer(&S.name, g_free); g_clear_pointer(&S.track, g_free);
	S.there = l->best != NULL;
	if(S.there) {
		GVariant *meta = g_variant_lookup_value(l->props, "Metadata", G_VARIANT_TYPE_VARDICT), *v;
		char *url = text_of(meta, "mpris:artUrl"), *path = NULL, *words = text_of(meta, "xesam:asText"), *title = text_of(meta, "xesam:title"), *by = NULL, **who = NULL;
		static char *had_words;
		gboolean b = FALSE;
		S.name = g_strdup(l->best);
		S.runs = l->rank == 0;
		if(!title) title = g_strdup("Playing");
		if(meta && g_variant_lookup(meta, "xesam:artist", "^as", &who)) { by = g_strjoinv(", ", who); g_strfreev(who); }
		if(meta && (v = g_variant_lookup_value(meta, "mpris:trackid", NULL))) {
			if(g_variant_is_of_type(v, G_VARIANT_TYPE_STRING) || g_variant_is_of_type(v, G_VARIANT_TYPE_OBJECT_PATH)) S.track = g_variant_dup_string(v, NULL);
			g_variant_unref(v);
		}
		S.length = 0;
		if(meta && (v = g_variant_lookup_value(meta, "mpris:length", NULL))) {
			if(g_variant_is_of_type(v, G_VARIANT_TYPE_INT64)) S.length = g_variant_get_int64(v) / 1e6;
			else if(g_variant_is_of_type(v, G_VARIANT_TYPE_UINT64)) S.length = g_variant_get_uint64(v) / 1e6;
			g_variant_unref(v);
		}
		S.can_next = g_variant_lookup(l->props, "CanGoNext", "b", &b) && b;
		S.can_previous = g_variant_lookup(l->props, "CanGoPrevious", "b", &b) && b;
		S.can_seek = g_variant_lookup(l->props, "CanSeek", "b", &b) && b;
		gboolean other = g_strcmp0(title, S.title) || g_strcmp0(by, S.by), told = other || g_strcmp0(words, had_words);
		if(other) { S.song++; S.sure = beside() ? SEEKING : NO; }
		g_free(S.title); g_free(S.by); g_free(S.album);
		S.title = title;
		S.by = by;
		S.album = text_of(meta, "xesam:album");
		if(told && (other || words)) {
			read_words(words);
			S.seeking = FALSE;
			S.sung = line_now();
			new_page();
			g_free(had_words);
			had_words = g_strdup(words);
		}
		if(url && g_str_has_prefix(url, "https://")) {
			if(g_strcmp0(url, S.url)) { g_free(S.url); S.url = g_strdup(url); fetch(url); }
		} else {
			if(url && g_str_has_prefix(url, "file://")) path = g_filename_from_uri(url, NULL, NULL);
			g_clear_pointer(&S.url, g_free);
			take_art(path);
		}
		g_free(url); g_free(path); g_free(words);
		if(meta) g_variant_unref(meta);
		if(S.wordy) ask_words();
	} else {
		S.runs = S.shown = FALSE;
		S.sure = NO;
	}
	if(S.there && !S.shown && !S.patience) S.patience = g_timeout_add(500, waited, NULL);
	ask_position();
	refresh();
	if(was != S.there || S.wordy) move();
}

static void look_free(Look *l) {
	g_free(l->best);
	if(l->props) g_variant_unref(l->props);
	g_free(l);
}

typedef struct { Look *look; char *name; } One;

static void heard(GObject *src, GAsyncResult *res, gpointer data) {
	One *o = data;
	Look *l = o->look;
	GVariant *v = g_dbus_connection_call_finish(G_DBUS_CONNECTION(src), res, NULL), *props = NULL;
	if(v) {
		const char *state = "";
		g_variant_get(v, "(@a{sv})", &props);
		g_variant_lookup(props, "PlaybackStatus", "&s", &state);
		int rank = !strcmp(state, "Playing") ? 0 : !strcmp(state, "Paused") ? 1 : 9;
		if(rank == 1) {                            /* one that rests counts only in the middle of something */
			GVariant *meta = g_variant_lookup_value(props, "Metadata", G_VARIANT_TYPE_VARDICT);
			char *t = text_of(meta, "xesam:title");
			if(!t) rank = 9;
			g_free(t);
			if(meta) g_variant_unref(meta);
		}
		if(rank < 9 && (!l->best || rank < l->rank || (rank == l->rank && strcmp(o->name, l->best) < 0))) {
			g_free(l->best);
			if(l->props) g_variant_unref(l->props);
			l->best = g_strdup(o->name);
			l->props = g_variant_ref(props);
			l->rank = rank;
		}
		g_variant_unref(props);
		g_variant_unref(v);
	}
	g_free(o->name);
	g_free(o);
	if(!--l->left) {
		if(l->round == S.round) take(l);
		look_free(l);
	}
}

static void named(GObject *src, GAsyncResult *res, gpointer data) {
	GVariant *v = g_dbus_connection_call_finish(G_DBUS_CONNECTION(src), res, NULL);
	Look *l = g_new0(Look, 1);
	l->round = GPOINTER_TO_UINT(data);
	l->left = 1;
	if(v) {
		char **names = NULL;
		g_variant_get(v, "(^as)", &names);
		for(char **n = names; *n; n++) if(g_str_has_prefix(*n, PREFIX ".")) {
			One *o = g_new0(One, 1);
			o->look = l;
			o->name = g_strdup(*n);
			l->left++;
			g_dbus_connection_call(S.bus, *n, AT, PROPS, "GetAll", g_variant_new("(s)", PLAYER), G_VARIANT_TYPE("(a{sv})"), G_DBUS_CALL_FLAGS_NO_AUTO_START, 1500, NULL, heard, o);
		}
		g_strfreev(names);
		g_variant_unref(v);
	}
	if(!--l->left) {
		if(l->round == S.round) take(l);
		look_free(l);
	}
}

static gboolean look_now(gpointer data) {
	(void)data;
	S.wait = 0;
	S.round++;
	g_dbus_connection_call(S.bus, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames", NULL, G_VARIANT_TYPE("(as)"), G_DBUS_CALL_FLAGS_NONE, 1500, NULL, named, GUINT_TO_POINTER(S.round));
	return G_SOURCE_REMOVE;
}

static void look(void) { if(S.bus && !S.wait) S.wait = g_timeout_add(30, look_now, NULL); }

static void changed(GDBusConnection *b, const char *a, const char *c, const char *d, const char *e, GVariant *f, gpointer g) {
	(void)b; (void)a; (void)c; (void)d; (void)e; (void)f; (void)g;
	look();
}

static void bus_there(GObject *src, GAsyncResult *res, gpointer data) {
	(void)src; (void)data;
	S.bus = g_bus_get_finish(res, NULL);
	if(!S.bus) return;
	g_dbus_connection_set_exit_on_close(S.bus, FALSE);         /* the lock screen stays, whatever happens to the bus */
	g_dbus_connection_signal_subscribe(S.bus, NULL, PROPS, "PropertiesChanged", AT, PLAYER, G_DBUS_SIGNAL_FLAGS_NONE, changed, NULL, NULL);
	g_dbus_connection_signal_subscribe(S.bus, NULL, PLAYER, "Seeked", AT, NULL, G_DBUS_SIGNAL_FLAGS_NONE, changed, NULL, NULL);
	g_dbus_connection_signal_subscribe(S.bus, "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", "/org/freedesktop/DBus", PREFIX, G_DBUS_SIGNAL_FLAGS_MATCH_ARG0_NAMESPACE, changed, NULL, NULL);
	look();
	ask_volume("");
}

/* -- where everything stands. The scene is laid out on a page 900 high, whatever the display. */
typedef struct { double x, y, w, h; } Box;
typedef struct { double u, W, H, clock, clock_y; Box bar, cover, words, pill; } Plan;

static double mixed(double a, double b, double t) { return a + (b - a) * t; }

static Plan plan(View *v) {
	Plan p;
	double w = gtk_widget_get_allocated_width(v->back), h = gtk_widget_get_allocated_height(v->back), o = v->open.at, s = v->side.at;
	p.u = CLAMP(MIN(h / 900, w / (BAR_W + 40)), 0.5, 1.7);
	p.W = w / p.u;
	p.H = h / p.u;
	double foot = gtk_widget_get_allocated_height(v->win->window_box) / p.u + 14, side = CLAMP(p.H - TOP - GAP - BAR_H - foot, 90, SIDE), all_h = side + GAP + BAR_H;
	double wide = CLAMP(p.W - BAR_W - 56 - 60, 160, WORDS), all = BAR_W + 56 + wide, x = mixed((p.W - BAR_W) / 2, (p.W - all) / 2, s), y = TOP + 26 * (1 - v->seen.at);
	p.clock = mixed(1, 0.60, o);
	p.clock_y = 78;
	p.cover = (Box){ x + (BAR_W - side) / 2, y, side, side };
	p.bar = (Box){ x, y + side + GAP, BAR_W, BAR_H };
	p.words = (Box){ (p.W - all) / 2 + BAR_W + 56, TOP - 6, wide, all_h + 6 };
	p.pill = (Box){ (p.W - PILL_W) / 2, p.H - foot - PILL_H - 8, PILL_W, PILL_H };
	return p;
}

/* All of the player: the card, the words and the bar beneath. */
static Box player(const Plan *p) { return (Box){ 0, TOP - 6, p->W, MAX(p->words.h, p->bar.y + BAR_H - TOP + 6) + 40 }; }

static void renew(View *v, const Box *b, double more) {
	Plan p = plan(v);
	v->mine = TRUE;
	if(v->chip) gtk_gl_area_queue_render(GTK_GL_AREA(v->back));                   /* it draws a whole picture as fast as a part */
	else if(!b) gtk_widget_queue_draw(v->back);
	else gtk_widget_queue_draw_area(v->back, (int)floor((b->x - more) * p.u), (int)floor((b->y - more) * p.u), (int)ceil((b->w + 2 * more) * p.u) + 2, (int)ceil((b->h + 2 * more) * p.u) + 2);
	v->mine = FALSE;
}

/* -- the password's part. GTK draws what lies over the scene anew whenever the scene moves; its soft shadows alone take 10 ms. So it is kept as a
   picture, until something in it changes: a letter, the light under the pointer, a message. */
static void on_stale(GdkWindow *w, cairo_region_t *r) {
	(void)r;
	for(guint i = 0; i < S.views->len; i++) {
		View *v = g_ptr_array_index(S.views, i);
		if(gtk_widget_get_window(v->win->window) == w && !v->mine) v->stale = TRUE;
	}
}

static gboolean draw_kept(GtkWidget *w, cairo_t *cr, View *v) {
	static gboolean inside;
	GdkRectangle clip, all = { 0, 0, gtk_widget_get_allocated_width(w), gtk_widget_get_allocated_height(w) };
	if(inside || !gdk_cairo_get_clip_rectangle(cr, &clip) || clip.width < all.width || clip.height < all.height) return FALSE;       /* a small part is drawn as ever */
	int k = gtk_widget_get_scale_factor(w);
	if(v->kept && (cairo_image_surface_get_width(v->kept) != all.width * k || cairo_image_surface_get_height(v->kept) != all.height * k)) g_clear_pointer(&v->kept, cairo_surface_destroy);
	if(!v->kept || v->stale) {
		if(!v->kept) {
			v->kept = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, all.width * k, all.height * k);
			cairo_surface_set_device_scale(v->kept, k, k);
		}
		cairo_t *on = cairo_create(v->kept);
		cairo_set_operator(on, CAIRO_OPERATOR_CLEAR);
		cairo_paint(on);
		cairo_set_operator(on, CAIRO_OPERATOR_OVER);
		inside = TRUE;
		gtk_widget_draw(w, on);
		inside = FALSE;
		cairo_destroy(on);
		v->stale = FALSE;
	}
	cairo_set_source_surface(cr, v->kept, 0, 0);
	cairo_paint(cr);
	return TRUE;
}

/* gtklock has made the window by the time it tells: then nobody hears of that any more, and what is typed would not be seen. */
static void on_window(GtkWidget *w, View *v) { v->stale = TRUE; gdk_window_set_invalidate_handler(gtk_widget_get_window(w), on_stale); move(); }

/* -- the pictures behind everything */
static gboolean own_wall(gpointer data) {
	View *v = data;
	v->own = 0;
	gtk_style_context_add_class(gtk_widget_get_style_context(v->win->window), "np-own");
	return G_SOURCE_REMOVE;
}

/* The picture of the lock screen once as large as the display, since to scale it anew for every frame takes 15 ms, and once soft, for the glass. */
static void take_wall(View *v, int W, int H) {
	GtkStyleContext *c = gtk_widget_get_style_context(v->win->window);
	if(v->wall) cairo_surface_destroy(v->wall);
	if(v->mist) cairo_surface_destroy(v->mist);
	int k = gtk_widget_get_scale_factor(v->win->window);
	v->wall = cairo_image_surface_create(CAIRO_FORMAT_RGB24, W * k, H * k);
	cairo_surface_set_device_scale(v->wall, k, k);
	v->wall_w = W;
	v->wall_h = H;
	cairo_t *cr = cairo_create(v->wall);
	gtk_style_context_save(c);
	gtk_style_context_remove_class(c, "np-own");
	gtk_render_background(c, cr, 0, 0, W, H);
	gtk_style_context_restore(c);
	cairo_destroy(cr);
	v->mist = cairo_image_surface_create(CAIRO_FORMAT_RGB24, SOFT_W, SOFT_H);
	cr = cairo_create(v->mist);
	cairo_scale(cr, (double)SOFT_W / W, (double)SOFT_H / H);
	cairo_set_source_surface(cr, v->wall, 0, 0);
	cairo_pattern_set_filter(cairo_get_source(cr), CAIRO_FILTER_GOOD);
	cairo_paint(cr);
	cairo_destroy(cr);
	v->light = brightness(v->mist);
	for(int i = 0; i < 2; i++) {                       /* shade where words stand, the more the brighter the picture is */
		double h = i ? SOFT_H : H, bright = v->light;
		cr = cairo_create(i ? v->mist : v->wall);
		cairo_pattern_t *g = cairo_pattern_create_linear(0, 0, 0, h);
		cairo_pattern_add_color_stop_rgba(g, 0, 0.02, 0.04, 0.09, 0.30 + 0.34 * bright);
		cairo_pattern_add_color_stop_rgba(g, 0.36, 0.02, 0.04, 0.09, 0.04 + 0.34 * bright);
		cairo_pattern_add_color_stop_rgba(g, 0.66, 0.02, 0.04, 0.09, 0.04 + 0.26 * bright);
		cairo_pattern_add_color_stop_rgba(g, 1, 0.02, 0.04, 0.09, 0.36 + 0.38 * bright);
		cairo_set_source(cr, g);
		cairo_paint(cr);
		cairo_pattern_destroy(g);
		cairo_destroy(cr);
	}
	blur(v->mist, 4, 2);
	if(!v->own) v->own = g_idle_add(own_wall, v);
}

/* A picture over the whole display, w x h as the widget counts. */
static void spread(cairo_t *cr, cairo_surface_t *s, double w, double h, double seen) {
	double sw = cairo_image_surface_get_width(s), sh = cairo_image_surface_get_height(s), k = MAX(w / sw, h / sh), dx = 1, dy = 1;
	cairo_surface_get_device_scale(cairo_get_target(cr), &dx, &dy);
	cairo_save(cr);
	cairo_translate(cr, (w - sw * k) / 2, (h - sh * k) / 2);
	cairo_scale(cr, k, k);
	cairo_set_source_surface(cr, s, 0, 0);
	cairo_pattern_set_filter(cairo_get_source(cr), fabs(k * dx - 1) < 0.002 ? CAIRO_FILTER_NEAREST : CAIRO_FILTER_BILINEAR);
	cairo_pattern_set_extend(cairo_get_source(cr), CAIRO_EXTEND_PAD);
	if(seen >= 1) cairo_paint(cr);
	else cairo_paint_with_alpha(cr, seen);
	cairo_restore(cr);
}

static void draw_light(cairo_t *cr, View *v, double w, double h) {
	double o = v->open.at;
	if(o < 0.998 || S.mix < 1 || !S.soft) {
		cairo_set_source_surface(cr, v->wall, 0, 0);
		cairo_paint(cr);
	}
	if(o < 0.002) return;
	for(int i = S.mix < 1 ? 0 : 1; i < 2; i++) {       /* the light of the last song, and over it that of this one; a plain one where there is no cover */
		cairo_surface_t *l = i ? S.soft : S.old_soft;
		if(l) spread(cr, l, w, h, o * (i ? S.mix : 1));
		else { cairo_set_source_rgba(cr, 0.09, 0.10, 0.15, o * (i ? S.mix : 1)); cairo_paint(cr); }
	}
}

/* -- the time, as glass: the light runs round every digit */
static void draw_date(cairo_t *cr, View *v, const Plan *p) {
	PangoRectangle all;
	PangoLayout *l = gtk_widget_create_pango_layout(v->win->date_label, gtk_label_get_text(GTK_LABEL(v->win->date_label)));
	pango_layout_get_pixel_extents(l, NULL, &all);
	for(int i = 1; i >= 0; i--) {
		cairo_move_to(cr, (p->W - all.width) / 2, 40 + i);
		if(i) cairo_set_source_rgba(cr, 0.02, 0.04, 0.09, 0.30);
		else cairo_set_source_rgba(cr, 1, 1, 1, 0.96);
		pango_cairo_show_layout(cr, l);
	}
	g_object_unref(l);
}

static void draw_clock(cairo_t *cr, View *v, const Plan *p) {
	PangoRectangle ink;
	PangoLayout *l = gtk_widget_create_pango_layout(v->win->clock_label, gtk_label_get_text(GTK_LABEL(v->win->clock_label)));
	pango_layout_get_pixel_extents(l, &ink, NULL);
	cairo_save(cr);
	cairo_translate(cr, p->W / 2, p->clock_y);
	cairo_scale(cr, p->clock, p->clock);
	cairo_move_to(cr, -ink.x - ink.width / 2.0, -ink.y);
	pango_cairo_layout_path(cr, l);
	cairo_pattern_t *g = cairo_pattern_create_linear(0, 0, 0, ink.height);
	cairo_pattern_add_color_stop_rgba(g, 0, 1, 1, 1, 0.80);
	cairo_pattern_add_color_stop_rgba(g, 1, 0.86, 0.91, 1, 0.56);
	cairo_set_source(cr, g);
	cairo_fill_preserve(cr);
	cairo_pattern_destroy(g);
	cairo_set_source_rgba(cr, 1, 1, 1, 0.78);
	cairo_set_line_width(cr, 1.6);
	cairo_set_line_join(cr, CAIRO_LINE_JOIN_ROUND);
	cairo_stroke(cr);
	cairo_restore(cr);
	g_object_unref(l);
}

enum { SHADE = 96, SHADE_IN = 24 };
static cairo_surface_t *shade(void) {
	const int n = SHADE, in = SHADE_IN;
	if(!S.shade) {
		S.shade = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, n, n);
		cairo_t *c = cairo_create(S.shade);
		round_box(c, in, in, n - 2 * in, n - 2 * in, 6);
		cairo_set_source_rgba(c, 0, 0, 0, 1);
		cairo_fill(c);
		cairo_destroy(c);
		blur(S.shade, 4, 3);
	}
	return S.shade;
}

static void draw_shade(cairo_t *cr, Box b, double seen) {
	const int n = SHADE, in = SHADE_IN;
	double k = b.w / (n - 2 * in);
	cairo_save(cr);
	cairo_translate(cr, b.x - in * k, b.y - in * k + b.w * 0.045);
	cairo_scale(cr, k, k);
	cairo_set_source_surface(cr, shade(), 0, 0);
	cairo_paint_with_alpha(cr, seen);
	cairo_restore(cr);
}

/* where there is no cover */
static void draw_note(cairo_t *cr, double n) {
	cairo_pattern_t *g = cairo_pattern_create_linear(0, 0, n, n);
	cairo_pattern_add_color_stop_rgb(g, 0, 0.42, 0.48, 0.66);
	cairo_pattern_add_color_stop_rgb(g, 1, 0.16, 0.18, 0.30);
	cairo_set_source(cr, g);
	cairo_paint(cr);
	cairo_pattern_destroy(g);
	double u = n / 24;                             /* a note */
	cairo_set_source_rgba(cr, 1, 1, 1, 0.82);
	cairo_arc(cr, 9 * u, 16.4 * u, 2.1 * u, 0, 2 * G_PI);
	cairo_fill(cr);
	cairo_arc(cr, 15.6 * u, 14.8 * u, 2.1 * u, 0, 2 * G_PI);
	cairo_fill(cr);
	cairo_set_line_width(cr, 1.1 * u);
	cairo_move_to(cr, 10.6 * u, 16.4 * u); cairo_line_to(cr, 10.6 * u, 7.6 * u); cairo_line_to(cr, 17.2 * u, 6 * u); cairo_line_to(cr, 17.2 * u, 14.8 * u);
	cairo_stroke(cr);
}

static void draw_cover(cairo_t *cr, View *v, Box b, double r) {
	double n = b.w;
	cairo_save(cr);
	cairo_translate(cr, b.x, b.y);
	round_box(cr, 0, 0, n, n, r);
	cairo_clip(cr);
	if(S.cover) {
		double k = n / cairo_image_surface_get_width(S.cover);
		cairo_scale(cr, k, k);
		cairo_set_source_surface(cr, S.cover, 0, 0);
		cairo_pattern_set_filter(cairo_get_source(cr), v->tick ? CAIRO_FILTER_BILINEAR : CAIRO_FILTER_GOOD);
		cairo_paint(cr);
	} else {
		draw_note(cr, n);
	}
	cairo_restore(cr);
	round_box(cr, b.x + 0.5, b.y + 0.5, n - 1, n - 1, r);
	cairo_set_source_rgba(cr, 1, 1, 1, 0.22);
	cairo_set_line_width(cr, 1);
	cairo_stroke(cr);
}

/* -- the slim bar of glass: the keys, the song with its line, the words, the volume */
static cairo_surface_t *sign(GtkWidget *w, const char *name, int size) {
	static GHashTable *kept;
	int k = gtk_widget_get_scale_factor(w);
	if(!kept) kept = g_hash_table_new_full(g_str_hash, g_str_equal, g_free, NULL);
	char *id = g_strdup_printf("%s %d %d", name, size, k);
	cairo_surface_t *s = g_hash_table_lookup(kept, id);
	if(s) { g_free(id); return s; }
	GdkRGBA white = { 1, 1, 1, 1 };
	GtkIconInfo *i = gtk_icon_theme_lookup_icon_for_scale(gtk_icon_theme_get_default(), name, size, k, GTK_ICON_LOOKUP_FORCE_SIZE);
	GdkPixbuf *p = i ? gtk_icon_info_load_symbolic(i, &white, NULL, NULL, NULL, NULL, NULL) : NULL;
	if(p) { s = gdk_cairo_surface_create_from_pixbuf(p, k, NULL); g_object_unref(p); }
	else s = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, 1, 1);
	if(i) g_object_unref(i);
	g_hash_table_insert(kept, id, s);
	return s;
}

static gboolean has_key(int k) { return k == KEY_BACK ? S.can_previous : k == KEY_NEXT ? S.can_next : k == KEY_PLAY ? TRUE : S.lines->len || (S.title && S.by && *S.by); }

/* The middle of a key on the card. */
static void key_at(int k, double *x, double *y) {
	*x = k == KEY_BACK ? BAR_W / 2.0 - 52 : k == KEY_PLAY ? BAR_W / 2.0 : k == KEY_NEXT ? BAR_W / 2.0 + 52 : BAR_W - 30;
	*y = KEYS_Y;
}

static void draw_text(cairo_t *cr, View *v, const char *text, const char *font, double x, double wide, double y, double alpha, gboolean middle) {
	PangoLayout *l = gtk_widget_create_pango_layout(v->back, text);
	PangoFontDescription *f = pango_font_description_from_string(font);
	int w = 0;
	pango_layout_set_font_description(l, f);
	pango_font_description_free(f);
	pango_layout_set_ellipsize(l, PANGO_ELLIPSIZE_END);
	pango_layout_set_single_paragraph_mode(l, TRUE);
	pango_layout_set_width(l, (int)(wide * PANGO_SCALE));
	pango_layout_set_auto_dir(l, FALSE);
	pango_layout_get_pixel_size(l, &w, NULL);
	cairo_move_to(cr, middle ? x + (wide - w) / 2 : x, y);
	cairo_set_source_rgba(cr, 1, 1, 1, alpha);
	pango_cairo_show_layout(cr, l);
	g_object_unref(l);
}

/* A line that is filled as far as part says. */
static void draw_line(cairo_t *cr, double x, double y, double w, double h, double part, double seen) {
	for(int i = 0; i < 2; i++) {
		double n = i ? w * CLAMP(part, 0, 1) : w;
		if(i && n < 0.5) break;
		round_box(cr, x, y - h / 2, MAX(n, h), h, h / 2);
		cairo_set_source_rgba(cr, 1, 1, 1, (i ? 0.96 : 0.26) * seen);
		cairo_fill(cr);
	}
}

static void draw_loud(cairo_t *cr, View *v, double x, double y, double w, double h) {
	const char *name = S.muted || S.volume == 0 ? "audio-volume-muted-symbolic" : S.volume < 34 ? "audio-volume-low-symbolic" : S.volume < 67 ? "audio-volume-medium-symbolic" : "audio-volume-high-symbolic";
	cairo_set_source_rgba(cr, 1, 1, 1, S.volume < 0 ? 0.36 : 0.94);
	cairo_mask_surface(cr, sign(v->back, name, 16), x - 24, y - 8);
	if(S.volume >= 0) draw_line(cr, x, y, w, h, S.muted ? 0 : S.volume / 100.0, 1);
}

/* The same by itself, while the keys for it are pressed. */
static void draw_pill(cairo_t *cr, View *v, const Plan *p) {
	Box b = p->pill;
	round_box(cr, b.x, b.y, b.w, b.h, b.h / 2);
	cairo_set_source_rgba(cr, 0.05, 0.07, 0.13, 0.62);
	cairo_fill_preserve(cr);
	cairo_set_source_rgba(cr, 1, 1, 1, 0.26);
	cairo_set_line_width(cr, 1);
	cairo_stroke(cr);
	draw_loud(cr, v, b.x + 38, b.y + b.h / 2, b.w - 56, 4);
}

/* The sign for the words: something said, in a bubble. */
static void draw_saying(cairo_t *cr, double x, double y) {
	cairo_save(cr);
	cairo_translate(cr, x, y);
	cairo_set_line_width(cr, 1.5);
	cairo_set_line_join(cr, CAIRO_LINE_JOIN_ROUND);
	cairo_new_sub_path(cr);
	cairo_arc(cr, 4.4, -3.4, 3.2, -G_PI_2, 0);
	cairo_arc(cr, 4.4, 1.2, 3.2, 0, G_PI_2);
	cairo_line_to(cr, -0.8, 4.4);
	cairo_line_to(cr, -4, 7.2);
	cairo_line_to(cr, -4, 4.4);
	cairo_arc(cr, -4.4, 1.2, 3.2, G_PI_2, G_PI);
	cairo_arc(cr, -4.4, -3.4, 3.2, G_PI, 1.5 * G_PI);
	cairo_close_path(cr);
	cairo_stroke(cr);
	for(int i = -1; i < 2; i += 2) {
		cairo_arc(cr, i * 2.2, -1.9, 1.25, 0, 2 * G_PI);
		cairo_fill(cr);
		cairo_move_to(cr, i * 2.2 + 0.7, -1.7);
		cairo_curve_to(cr, i * 2.2 + 0.7, -0.4, i * 2.2, 0.4, i * 2.2 - 0.7, 0.7);
		cairo_set_line_width(cr, 1.1);
		cairo_stroke(cr);
	}
	cairo_restore(cr);
}

static void draw_written(cairo_t *cr, View *v, const Plan *p) {
	static const char *const names[KEYS] = { "media-skip-backward-symbolic", NULL, "media-skip-forward-symbolic", NULL };
	gboolean by = S.by && *S.by;
	double low = S.length > 1 ? 0 : 12;            /* a radio has no line */
	cairo_save(cr);
	cairo_translate(cr, p->bar.x, p->bar.y);
	draw_text(cr, v, S.title ? S.title : "", "Quicksand, Vazirmatn Bold 16px", 18, BAR_W - 36, low + (by ? 10 : 20), 1, TRUE);
	if(by) draw_text(cr, v, S.by, "Quicksand, Vazirmatn SemiBold 13px", 18, BAR_W - 36, low + 32, 0.80, TRUE);
	if(S.length > 1) {                             /* what has gone, the line, what is left */
		gboolean on = v->hot == HOT_BAR || v->pulls == HOT_BAR;
		double now = MIN(seconds(), S.length);
		char *a = clock_text(now), *b = clock_text(S.length - now), *left = g_strconcat("-", b, NULL);
		draw_text(cr, v, a, "Quicksand, Vazirmatn SemiBold 11.5px", 12, 38, LINE_Y - 7.5, 0.80, TRUE);
		draw_text(cr, v, left, "Quicksand, Vazirmatn SemiBold 11.5px", BAR_W - 50, 38, LINE_Y - 7.5, 0.80, TRUE);
		draw_line(cr, LINE_X, LINE_Y, LINE_W, on ? 7 : 4, now / S.length, 1);
		g_free(a); g_free(b); g_free(left);
	}
	for(int k = 0; k < KEYS; k++) {
		if(k == KEY_WORDS && !has_key(k)) continue;
		int size = k == KEY_PLAY ? 28 : 20;
		double kx, ky;
		gboolean on = k == KEY_WORDS && beside();
		key_at(k, &kx, &ky);
		if(on || (v->hot == k && has_key(k))) {
			cairo_arc(cr, kx, ky, k == KEY_PLAY ? 22 : k == KEY_WORDS ? 15 : 18, 0, 2 * G_PI);
			cairo_set_source_rgba(cr, 1, 1, 1, on ? 0.94 : v->held ? 0.34 : 0.20);
			cairo_fill(cr);
		}
		if(on) cairo_set_source_rgba(cr, 0.08, 0.09, 0.12, 1);
		else cairo_set_source_rgba(cr, 1, 1, 1, has_key(k) ? 0.96 : 0.36);
		if(k == KEY_WORDS) draw_saying(cr, kx, ky);
		else cairo_mask_surface(cr, sign(v->back, k == KEY_PLAY ? S.runs ? "media-playback-pause-symbolic" : "media-playback-start-symbolic" : names[k], size), kx - size / 2.0, ky - size / 2.0);
	}
	draw_loud(cr, v, LOUD_X, KEYS_Y, LOUD_W, v->hot == HOT_LOUD || S.loud ? 5 : 3);
	cairo_restore(cr);
}

static void draw_glass(cairo_t *cr, View *v, const Plan *p, Box c, double r, double seen) {
	double o = v->open.at;
	if(seen < 1) cairo_push_group(cr);
	cairo_save(cr);
	round_box(cr, c.x, c.y, c.w, c.h, r);
	cairo_clip(cr);
	if(o < 0.998) {                                    /* what lies behind, soft: glass */
		cairo_save(cr);
		cairo_scale(cr, 1 / p->u, 1 / p->u);
		spread(cr, v->mist, p->W * p->u, p->H * p->u, 1);
		if(o > 0.002 && S.soft) spread(cr, S.soft, p->W * p->u, p->H * p->u, o * S.mix);
		cairo_restore(cr);
	}
	cairo_set_source_rgba(cr, 0.04, 0.06, 0.12, 0.42 * v->light * (1 - o));       /* the glass is smoked over a bright picture */
	cairo_paint(cr);
	cairo_pattern_t *g = cairo_pattern_create_linear(c.x, c.y, c.x + c.w * 0.3, c.y + c.h);
	cairo_pattern_add_color_stop_rgba(g, 0, 1, 1, 1, 0.24);
	cairo_pattern_add_color_stop_rgba(g, 1, 1, 1, 1, 0.12);
	cairo_set_source(cr, g);
	cairo_paint(cr);
	cairo_pattern_destroy(g);
	cairo_restore(cr);
	round_box(cr, c.x + 0.6, c.y + 0.6, c.w - 1.2, c.h - 1.2, r - 0.6);
	g = cairo_pattern_create_linear(c.x, c.y, c.x + c.w, c.y + c.h);
	cairo_pattern_add_color_stop_rgba(g, 0, 1, 1, 1, 0.62);
	cairo_pattern_add_color_stop_rgba(g, 0.5, 1, 1, 1, 0.20);
	cairo_pattern_add_color_stop_rgba(g, 1, 1, 1, 1, 0.50);
	cairo_set_source(cr, g);
	cairo_set_line_width(cr, 1.2);
	cairo_stroke(cr);
	cairo_pattern_destroy(g);
	if(seen < 1) { cairo_pop_group_to_source(cr); cairo_paint_with_alpha(cr, seen); }
}

/* -- the words */
static void row_free(View *v, guint i) {                   /* the chip lets go of it the next time it draws */
	Sheet *s = g_ptr_array_index(v->rows, i);
	if(s && s->id) g_array_append_val(v->gone, s->id);
	g_free(s);
	g_ptr_array_index(v->rows, i) = NULL;
}

static void page_free(View *v) {
	if(v->page) g_ptr_array_unref(v->page);
	if(v->tops) g_array_unref(v->tops);
	for(guint i = 0; v->rows && i < v->rows->len; i++) row_free(v, i);
	if(v->rows) g_ptr_array_set_size(v->rows, 0);
	v->page = NULL;
	v->tops = NULL;
}

/* 1 for a line written from the right, -1 from the left, 0 where nothing says so: a sign, a number, nothing at all. */
static int written_from(const char *t) {
	for(; *t; t = g_utf8_next_char(t)) {
		gunichar c = g_utf8_get_char(t);
		if(g_unichar_isalpha(c)) return (c >= 0x590 && c < 0x900) || (c >= 0xFB1D && c < 0xFF00) ? 1 : -1;
	}
	return 0;
}

/* All lines, laid out once for each song and width. */
static void lay(View *v, double wide) {
	if(v->page && fabs(v->wide - wide) < 0.5) return;
	page_free(v);
	v->page = g_ptr_array_new_with_free_func(g_object_unref);
	v->tops = g_array_new(FALSE, FALSE, sizeof(double));
	v->wide = wide;
	double y = 0;
	gboolean none = !S.lines->len, right = FALSE;
	for(guint i = 0; i < S.lines->len && !right; i++) {       /* a pause in a song written from the right stands there too */
		int side = written_from(g_array_index(S.lines, Line, i).text);
		if(side < 0) break;
		right = side > 0;
	}
	for(guint i = 0; i < MAX(1, S.lines->len); i++) {
		const char *t = none ? (S.seeking ? "Looking for the words…" : "There are no words for this song") : g_array_index(S.lines, Line, i).text;
		int h;
		PangoLayout *p = gtk_widget_create_pango_layout(v->back, *t ? t : S.timed ? "\342\231\252" : " ");
		PangoFontDescription *f = pango_font_description_from_string(none ? "Quicksand, Vazirmatn Bold 20px" : S.timed ? "Quicksand, Vazirmatn Bold 25px" : "Quicksand, Vazirmatn SemiBold 19px");
		pango_layout_set_font_description(p, f);
		pango_font_description_free(f);
		pango_layout_set_width(p, (int)(wide * PANGO_SCALE));
		pango_layout_set_wrap(p, PANGO_WRAP_WORD_CHAR);
		if(right && !none && !written_from(t)) pango_layout_set_alignment(p, PANGO_ALIGN_RIGHT);
		pango_layout_get_pixel_size(p, NULL, &h);
		g_ptr_array_add(v->page, p);
		g_array_append_val(v->tops, y);
		y += h + (S.timed ? 20 : 7);
	}
	g_array_append_val(v->tops, y);
}

static void draw_words(cairo_t *cr, View *v, const Plan *p) {
	Box b = p->words;
	double s = v->side.at, y = (S.timed ? b.h * 0.30 : S.lines->len ? 26 : b.h * 0.42) - v->glide.at + 150 * (1 - s);
	if(s < 0.004) return;
	lay(v, b.w);
	cairo_save(cr);
	cairo_rectangle(cr, b.x - 6, b.y, b.w + 12, b.h);
	cairo_clip(cr);
	cairo_push_group(cr);
	for(guint i = 0; i < v->page->len; i++) {
		double top = y + g_array_index(v->tops, double, i), high = g_array_index(v->tops, double, i + 1) - g_array_index(v->tops, double, i);
		if(top + high < 0) continue;
		if(top > b.h) break;
		double near = S.timed ? CLAMP(1 - fabs((double)i - v->sung.at), 0, 1) : 0;      /* the light passes from line to line */
		cairo_set_source_rgba(cr, 1, 1, 1, S.timed ? 0.46 + 0.54 * near : 0.92);
		cairo_move_to(cr, b.x, b.y + top);
		pango_cairo_show_layout(cr, g_ptr_array_index(v->page, i));
	}
	cairo_pattern_t *what = cairo_pop_group(cr), *g = cairo_pattern_create_linear(0, b.y, 0, b.y + b.h);        /* it fades at the top and the foot */
	cairo_pattern_add_color_stop_rgba(g, 0, 0, 0, 0, 0);
	cairo_pattern_add_color_stop_rgba(g, S.timed ? 0.15 : 0.05, 0, 0, 0, s);
	cairo_pattern_add_color_stop_rgba(g, 0.80, 0, 0, 0, s);
	cairo_pattern_add_color_stop_rgba(g, 1, 0, 0, 0, 0);
	cairo_set_source(cr, what);
	cairo_mask(cr, g);
	cairo_pattern_destroy(what);
	cairo_pattern_destroy(g);
	cairo_restore(cr);
}

static gboolean draw(GtkWidget *w, cairo_t *cr, View *v) {
	if(v->chip) return FALSE;
	int W = gtk_widget_get_allocated_width(w), H = gtk_widget_get_allocated_height(w);
	if(!v->wall || v->wall_w != W || v->wall_h != H) take_wall(v, W, H);
	Plan p = plan(v);
	draw_light(cr, v, W, H);
	cairo_scale(cr, p.u, p.u);
	draw_date(cr, v, &p);
	draw_clock(cr, v, &p);
	if(v->loud.at > 0.004 && S.volume >= 0) {
		cairo_push_group(cr);
		draw_pill(cr, v, &p);
		cairo_pop_group_to_source(cr);
		cairo_paint_with_alpha(cr, v->loud.at);
	}
	if(v->seen.at < 0.004) return TRUE;
	if(v->seen.at < 0.996) cairo_push_group(cr);
	draw_words(cr, v, &p);
	draw_shade(cr, p.cover, 0.62);
	draw_cover(cr, v, p.cover, 18);
	draw_glass(cr, v, &p, p.bar, 24, 1);
	draw_written(cr, v, &p);
	if(v->seen.at < 0.996) { cairo_pop_group_to_source(cr); cairo_paint_with_alpha(cr, v->seen.at); }
	return TRUE;
}

/* -- the chip: cairo writes the words, the time and the signs once, each on a sheet of its own; the chip lays them over the light, in every picture anew */
static const char *VERTEX = "#version 150\n"
	"uniform vec4 box; uniform vec2 size; out vec2 uv; out vec2 at;\n"
	"void main() { uv = vec2(gl_VertexID & 1, gl_VertexID >> 1); at = box.xy + uv * box.zw; gl_Position = vec4(at.x / size.x * 2.0 - 1.0, 1.0 - at.y / size.y * 2.0, 0.0, 1.0); }\n";
enum { LIGHT, SHEET, GLASS, COVER };
static const char *FRAGMENT = "#version 150\n"
	"in vec2 uv; in vec2 at; out vec4 c;\n"
	"uniform int kind; uniform vec4 box; uniform vec2 size; uniform sampler2D a, b, d; uniform vec2 sb, sd;\n"
	"uniform float open, mixing, seen, bright, corner, dot; uniform vec4 fade;\n"
	"vec2 fit(vec2 s) { float k = max(size.x / s.x, size.y / s.y); return (at - (size - s * k) * 0.5) / (s * k); }\n"
	/* the light of the last song, and over it that of this one; a plain one where there is no cover */
	"vec3 glow(vec3 x) { vec3 plain = vec3(0.09, 0.10, 0.15);\n"
	"  if(open < 0.002) return x;\n"
	"  if(mixing < 1.0) x = mix(x, sb.x > 0.0 ? texture(b, fit(sb)).rgb : plain, open);\n"
	"  return mix(x, sd.x > 0.0 ? texture(d, fit(sd)).rgb : plain, open * mixing); }\n"
	"float edge(float r) { vec2 h = box.zw * 0.5, q = abs(at - box.xy - h) - h + r; return length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r; }\n"
	"float line(float e, float wide) { return clamp(0.5 + wide * 0.5 - abs(e + wide * 0.5), 0.0, 1.0); }\n"
	/* a grain finer than one step of colour, so that soft light shows no bands */
	"float grain() { return (fract(sin(gl_FragCoord.x * 12.9898 + gl_FragCoord.y * 78.233) * 43758.5453) - 0.5) / 255.0; }\n"
	"void main() {\n"
	"  if(kind == 0) c = vec4(glow(texture(a, uv).rgb) + (open > 0.002 ? grain() : 0.0), 1.0);\n"
	"  else if(kind == 1) { float y = (at.y - fade.x) / fade.y; c = texture(a, uv) * seen * (fade.y > 0.0 ? clamp(min(y / fade.z, (1.0 - y) / 0.2), 0.0, 1.0) : 1.0); }\n"
	"  else if(kind == 2) {\n"
	"    vec3 x = mix(glow(texture(a, at / size).rgb), vec3(0.04, 0.06, 0.12), 0.42 * bright * (1.0 - open)); vec2 p = at - box.xy, g = vec2(box.z * 0.3, box.w);\n"
	"    x = mix(x, vec3(1.0), mix(0.24, 0.12, clamp((p.x * g.x + p.y * g.y) / (g.x * g.x + g.y * g.y), 0.0, 1.0)));\n"
	"    float e = edge(corner), t = clamp((p.x * box.z + p.y * box.w) / (box.z * box.z + box.w * box.w), 0.0, 1.0);\n"
	"    x = mix(x, vec3(1.0), line(e, 1.2 * dot) * (t < 0.5 ? mix(0.62, 0.20, t * 2.0) : mix(0.20, 0.50, t * 2.0 - 1.0)));\n"
	"    c = vec4(x + grain(), 1.0) * clamp(0.5 - e, 0.0, 1.0) * seen;\n"
	"  } else { float e = edge(corner); vec3 x = mix(texture(b, uv).rgb, texture(a, uv).rgb, mixing);\n"
	"    c = vec4(mix(x, vec3(1.0), line(e, dot) * 0.22), 1.0) * clamp(0.5 - e, 0.0, 1.0) * seen; }\n"
	"}\n";

static GLint spot(View *v, const char *name) { return glGetUniformLocation(v->program, name); }

static GLuint part(GLenum kind, const char *text) {
	GLuint s = glCreateShader(kind);
	GLint good = 0;
	glShaderSource(s, 1, &text, NULL);
	glCompileShader(s);
	glGetShaderiv(s, GL_COMPILE_STATUS, &good);
	if(good) return s;
	char why[600] = "";
	glGetShaderInfoLog(s, sizeof why, NULL, why);
	g_message("the lock screen is drawn without the graphics chip: %s", why);
	glDeleteShader(s);
	return 0;
}

static void hold(GLuint unit, GLuint id) { glActiveTexture(GL_TEXTURE0 + unit); glBindTexture(GL_TEXTURE_2D, id); }

/* Gives the chip a picture. */
static void give(GLuint *id, cairo_surface_t *s, gboolean small) {
	if(!*id) glGenTextures(1, id);
	hold(0, *id);
	cairo_surface_flush(s);
	glPixelStorei(GL_UNPACK_ROW_LENGTH, cairo_image_surface_get_stride(s) / 4);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
	glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, small ? GL_LINEAR_MIPMAP_LINEAR : GL_LINEAR);
	glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, cairo_image_surface_get_width(s), cairo_image_surface_get_height(s), 0, GL_BGRA, GL_UNSIGNED_BYTE, cairo_image_surface_get_data(s));
	if(small) glGenerateMipmap(GL_TEXTURE_2D);
	glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
}

/* A part of the page is drawn on its sheet: the box b, as large as the plan p says. */
static void write_sheet(View *v, Sheet *s, Box b, const Plan *p, void (*paint)(cairo_t *, View *, const Plan *)) {
	int k = gtk_widget_get_scale_factor(v->back);
	s->w = MAX(1, (int)ceil(b.w * p->u * k));
	s->h = MAX(1, (int)ceil(b.h * p->u * k));
	cairo_surface_t *on = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, s->w, s->h);
	cairo_surface_set_device_scale(on, k, k);
	cairo_t *cr = cairo_create(on);
	cairo_scale(cr, p->u, p->u);
	cairo_translate(cr, -b.x, -b.y);
	paint(cr, v, p);
	cairo_destroy(cr);
	give(&s->id, on, FALSE);
	cairo_surface_destroy(on);
}

static void lay_down(View *v, int kind, double x, double y, double w, double h, double seen) {
	glUniform1i(spot(v, "kind"), kind);
	glUniform4f(spot(v, "box"), x, y, w, h);
	glUniform1f(spot(v, "seen"), seen);
	glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);
}

/* A sheet stands on whole dots, so that what is written on it stays sharp. */
static void lay_sheet(View *v, const Sheet *s, double x, double y, double seen) {
	hold(0, s->id);
	lay_down(v, SHEET, round(x), round(y), s->w, s->h, seen);
}

static Box clock_box(View *v, const Plan *p) {
	PangoRectangle ink;
	PangoLayout *l = gtk_widget_create_pango_layout(v->win->clock_label, gtk_label_get_text(GTK_LABEL(v->win->clock_label)));
	pango_layout_get_pixel_extents(l, &ink, NULL);
	g_object_unref(l);
	double w = (ink.width + 8) * p->clock, h = (ink.height + 8) * p->clock;
	return (Box){ (p->W - w) / 2, p->clock_y - 4 * p->clock, w, h };
}

static Said say(View *v, double dots) {
	Said s;
	memset(&s, 0, sizeof s);                           /* they are compared byte by byte */
	s.length = S.length;
	s.dots = dots;
	s.hot = v->hot;
	s.volume = S.volume;
	s.bar = S.length > 1 ? (int)round(seconds() / S.length * LINE_W * dots) : 0;
	s.left = (int)(S.length - seconds() + 0.05);
	s.song = S.song;
	s.held = v->held;
	s.runs = S.runs;
	s.wordy = beside();
	s.muted = S.muted;
	s.loud = S.loud;
	for(int k = 0; k < KEYS; k++) s.keys |= (has_key(k) ? 1 : 0) << k;
	return s;
}

/* The covers and their light, when another song has begun; what was there stays until the new one has come over it. */
static void take_covers(View *v) {
	if(v->art == S.art_id && v->cover_id[0]) return;
	v->art = S.art_id;
	GLuint old = v->cover_id[1];
	v->cover_id[1] = v->cover_id[0];
	v->cover_id[0] = old;
	cairo_surface_t *c = S.cover ? cairo_surface_reference(S.cover) : cairo_image_surface_create(CAIRO_FORMAT_RGB24, 2 * SIDE, 2 * SIDE);
	if(!S.cover) { cairo_t *cr = cairo_create(c); draw_note(cr, 2 * SIDE); cairo_destroy(cr); }
	give(&v->cover_id[0], c, TRUE);
	cairo_surface_destroy(c);
	if(!v->cover_id[1]) S.mix = 1;
	for(int i = 0; i < 2; i++) {
		cairo_surface_t *l = i ? S.old_soft : S.soft;
		v->soft_w[i] = v->soft_h[i] = 0;
		if(!l) continue;
		give(&v->soft_id[i], l, FALSE);
		v->soft_w[i] = cairo_image_surface_get_width(l);
		v->soft_h[i] = cairo_image_surface_get_height(l);
	}
}

static void lay_words(View *v, const Plan *p, double d) {
	Box b = p->words;
	double s = v->side.at, y = (S.timed ? b.h * 0.30 : S.lines->len ? 26 : b.h * 0.42) - v->glide.at + 150 * (1 - s);
	if(s < 0.004) return;
	lay(v, b.w);
	g_ptr_array_set_size(v->rows, v->page->len);
	glUniform4f(spot(v, "fade"), b.y * d, b.h * d, S.timed ? 0.15 : 0.05, 0);
	for(guint i = 0; i < v->page->len; i++) {
		double top = y + g_array_index(v->tops, double, i), high = g_array_index(v->tops, double, i + 1) - g_array_index(v->tops, double, i);
		Sheet *t = g_ptr_array_index(v->rows, i);
		if(top + high < 0 || top > b.h) {
			if(t && (top + high < -3 * b.h || top > 4 * b.h)) row_free(v, i);
			continue;
		}
		if(!t || fabs(t->drawn - d) > 1e-6) {
			if(!t) g_ptr_array_index(v->rows, i) = t = g_new0(Sheet, 1);
			int k = gtk_widget_get_scale_factor(v->back);
			t->w = (int)ceil((b.w + 12) * d);
			t->h = (int)ceil((high + 6) * d);
			cairo_surface_t *on = cairo_image_surface_create(CAIRO_FORMAT_ARGB32, t->w, t->h);
			cairo_surface_set_device_scale(on, k, k);
			cairo_t *cr = cairo_create(on);
			cairo_scale(cr, p->u, p->u);
			cairo_set_source_rgb(cr, 1, 1, 1);
			cairo_move_to(cr, 6, 3);
			pango_cairo_show_layout(cr, g_ptr_array_index(v->page, i));
			cairo_destroy(cr);
			give(&t->id, on, FALSE);
			cairo_surface_destroy(on);
			t->drawn = d;
		}
		double near = S.timed ? CLAMP(1 - fabs((double)i - v->sung.at), 0, 1) : 0;      /* the light passes from line to line */
		lay_sheet(v, t, (b.x - 6) * d, (b.y + top - 3) * d, (S.timed ? 0.46 + 0.54 * near : 0.92) * s * v->seen.at);
	}
	glUniform4f(spot(v, "fade"), 0, 0, 0, 0);
}

static void on_realize(GtkWidget *w, View *v) {
	gtk_gl_area_make_current(GTK_GL_AREA(w));
	v->program = v->points = v->wall_id = v->mist_id = v->shade_id = 0;
	memset(v->cover_id, 0, sizeof v->cover_id);
	memset(v->soft_id, 0, sizeof v->soft_id);
	v->date = v->time = v->bar = v->pill = (Sheet){ 0 };
	v->wall_w = 0;
	page_free(v);
	g_array_set_size(v->gone, 0);
	g_clear_pointer(&v->now, g_free);
	GLuint a = 0, b = 0;
	GLint good = 0;
	if(!gtk_gl_area_get_error(GTK_GL_AREA(w)) && (a = part(GL_VERTEX_SHADER, VERTEX)) && (b = part(GL_FRAGMENT_SHADER, FRAGMENT))) {
		v->program = glCreateProgram();
		glAttachShader(v->program, a);
		glAttachShader(v->program, b);
		glLinkProgram(v->program);
		glGetProgramiv(v->program, GL_LINK_STATUS, &good);
		glGenVertexArrays(1, &v->points);
	}
	v->chip = good;                                    /* without it cairo draws the scene */
}

static gboolean render(GtkGLArea *area, GdkGLContext *c, View *v) {
	(void)c;
	GtkWidget *w = GTK_WIDGET(area);
	int W = gtk_widget_get_allocated_width(w), H = gtk_widget_get_allocated_height(w), k = gtk_widget_get_scale_factor(w);
	if(!v->chip) return FALSE;
	if(v->gone->len) { glDeleteTextures(v->gone->len, (GLuint *)(void *)v->gone->data); g_array_set_size(v->gone, 0); }
	if(v->wall_w != W || v->wall_h != H) {
		take_wall(v, W, H);
		give(&v->wall_id, v->wall, FALSE);
		give(&v->mist_id, v->mist, FALSE);
		g_clear_pointer(&v->wall, cairo_surface_destroy);
		g_clear_pointer(&v->mist, cairo_surface_destroy);
	}
	Plan p = plan(v);
	double d = p.u * k, o = v->open.at;
	take_covers(v);
	/* what is written anew */
	char *now = g_strdup_printf("%s|%s|%g", gtk_label_get_text(GTK_LABEL(v->win->date_label)), gtk_label_get_text(GTK_LABEL(v->win->clock_label)), d);
	gboolean other = g_strcmp0(now, v->now);
	Plan q = p;
	q.clock = o > 0.001 && o < 0.999 ? 1 : p.clock;    /* while it moves it is drawn once, at its largest */
	Box date = { 0, 36, p.W, 40 }, time = clock_box(v, &p);
	if(other) write_sheet(v, &v->date, date, &p, draw_date);
	if(other || fabs(q.clock - v->time.drawn) > 1e-6) { write_sheet(v, &v->time, clock_box(v, &q), &q, draw_clock); v->time.drawn = q.clock; }
	g_free(v->now);
	v->now = now;

	glUseProgram(v->program);
	glBindVertexArray(v->points);
	glDisable(GL_DEPTH_TEST);
	glUniform2f(spot(v, "size"), W * k, H * k);
	glUniform1i(spot(v, "a"), 0);
	glUniform1i(spot(v, "b"), 1);
	glUniform1i(spot(v, "d"), 2);
	glUniform2f(spot(v, "sb"), v->soft_w[1], v->soft_h[1]);
	glUniform2f(spot(v, "sd"), v->soft_w[0], v->soft_h[0]);
	glUniform1f(spot(v, "open"), o);
	glUniform1f(spot(v, "mixing"), S.mix);
	glUniform1f(spot(v, "bright"), v->light);
	glUniform1f(spot(v, "dot"), d);
	glUniform4f(spot(v, "fade"), 0, 0, 0, 0);
	glDisable(GL_BLEND);
	hold(1, v->soft_id[1]);
	hold(2, v->soft_id[0]);
	hold(0, v->wall_id);
	lay_down(v, LIGHT, 0, 0, W * k, H * k, 1);
	glEnable(GL_BLEND);
	glBlendFunc(GL_ONE, GL_ONE_MINUS_SRC_ALPHA);
	lay_sheet(v, &v->date, date.x * d, date.y * d, 1);
	if(v->time.drawn == p.clock) lay_sheet(v, &v->time, time.x * d, time.y * d, 1);
	else { hold(0, v->time.id); lay_down(v, SHEET, time.x * d, time.y * d, time.w * d, time.h * d, 1); }
	if(v->loud.at > 0.004 && S.volume >= 0) {
		Said s = say(v, d);
		Box b = { p.pill.x - 1, p.pill.y - 1, p.pill.w + 2, p.pill.h + 2 };
		if(!v->pill.id || s.volume != v->pill_said.volume || s.muted != v->pill_said.muted || s.dots != v->pill_said.dots) write_sheet(v, &v->pill, b, &p, draw_pill);
		v->pill_said = s;
		lay_sheet(v, &v->pill, b.x * d, b.y * d, v->loud.at);
	}
	if(v->seen.at < 0.004) return TRUE;
	lay_words(v, &p, d);
	Said s = say(v, d);
	Box b = p.bar, n = p.cover;
	double e = n.w / (SHADE - 2 * SHADE_IN);
	if(!v->shade_id) give(&v->shade_id, shade(), FALSE);
	hold(0, v->shade_id);
	lay_down(v, SHEET, (n.x - SHADE_IN * e) * d, (n.y - SHADE_IN * e + n.w * 0.045) * d, SHADE * e * d, SHADE * e * d, 0.62 * v->seen.at);
	hold(0, v->cover_id[0]);
	hold(1, v->cover_id[v->cover_id[1] ? 1 : 0]);
	glUniform1f(spot(v, "corner"), 18 * d);
	lay_down(v, COVER, n.x * d, n.y * d, n.w * d, n.h * d, v->seen.at);
	hold(0, v->mist_id);
	hold(1, v->soft_id[1]);
	glUniform1f(spot(v, "corner"), 24 * d);
	lay_down(v, GLASS, b.x * d, b.y * d, b.w * d, b.h * d, v->seen.at);
	if(!v->bar.id || memcmp(&s, &v->said, sizeof s)) write_sheet(v, &v->bar, b, &p, draw_written);
	memcpy(&v->said, &s, sizeof s);
	lay_sheet(v, &v->bar, b.x * d, b.y * d, v->seen.at);
	return TRUE;
}

/* What is typed in the field is not seen until something is: GTK hides a hint while the field has the keyboard, and it always has it here. */
static gboolean draw_hint(GtkWidget *w, cairo_t *cr, gpointer data) {
	(void)data;
	if(gtk_entry_get_text_length(GTK_ENTRY(w))) return FALSE;
	int h, x = 0, y = 0;
	PangoLayout *l = gtk_widget_create_pango_layout(w, "Enter Password");
	gtk_entry_get_layout_offsets(GTK_ENTRY(w), &x, &y);
	pango_layout_get_pixel_size(l, NULL, &h);
	cairo_move_to(cr, x + 3, (gtk_widget_get_allocated_height(w) - h) / 2.0);
	cairo_set_source_rgba(cr, 1, 1, 1, 0.66);
	pango_cairo_show_layout(cr, l);
	g_object_unref(l);
	return FALSE;
}

/* -- movement: every value is drawn to its place by a spring that never swings past it, and can be turned round at any moment */
static gboolean toward(Run *r, double goal, double dt, double pull, double near) {
	double d = r->at - goal, c = r->speed + pull * d, e = exp(-pull * dt);
	r->at = goal + (d + c * dt) * e;
	r->speed = (r->speed - pull * c * dt) * e;
	if(fabs(r->at - goal) < near && fabs(r->speed) < near * 40) { r->at = goal; r->speed = 0; return FALSE; }
	return TRUE;
}

static int under(View *v, double x, double y);
static void set_hot(View *v, int hot, gboolean held);

static double words_goal(View *v) {
	if(!S.timed || !v->tops || S.sung < 0 || S.sung >= (int)v->page->len) return 0;
	return g_array_index(v->tops, double, S.sung);
}

static gboolean step(GtkWidget *w, GdkFrameClock *clock, gpointer data) {
	(void)w;
	View *v = data;
	gint64 now = gdk_frame_clock_get_frame_time(clock);
	double dt = CLAMP((now - v->last) / 1e6, 0, 0.034), open = v->open.at, side = v->side.at, seen = v->seen.at, glide = v->glide.at, sung = v->sung.at;
	v->last = now;
	gboolean more = toward(&v->open, S.there && S.shown, dt, 12, 0.0008), fresh = S.mix < 1;
	more |= toward(&v->side, beside(), dt, 14, 0.0008);
	more |= toward(&v->seen, S.there && S.shown, dt, 12, 0.002);
	double loud = v->loud.at;
	more |= toward(&v->loud, S.loud && !S.there, dt, 18, 0.004);
	if(v->side.at > 0) {
		lay(v, plan(v).words.w);
		more |= toward(&v->glide, words_goal(v), dt, 9, 0.2);
		more |= toward(&v->sung, S.sung, dt, 14, 0.01);
	} else { v->glide = (Run){ words_goal(v), 0 }; v->sung = (Run){ S.sung, 0 }; }
	if(fresh) { S.mix = MIN(1, S.mix + dt / 0.5 / MAX(1, S.views->len)); more = TRUE; }
	if(!more) { v->tick = 0; set_hot(v, under(v, v->px, v->py), v->held); }      /* the keys have moved away from under the pointer */
	if(loud != v->loud.at) { Plan p = plan(v); renew(v, &p.pill, 4); }
	if(open != v->open.at || fresh || !more) renew(v, NULL, 0);
	else if(side != v->side.at || seen != v->seen.at) {
		Plan p = plan(v);
		Box all = player(&p);
		renew(v, &all, 0);
	} else if(glide != v->glide.at || sung != v->sung.at) {
		Plan p = plan(v);
		renew(v, &p.words, 8);
	}
	return more ? G_SOURCE_CONTINUE : G_SOURCE_REMOVE;
}

static void move(void) {
	for(guint i = 0; i < S.views->len; i++) {
		View *v = g_ptr_array_index(S.views, i);
		if(v->tick || !gtk_widget_get_realized(v->win->window)) continue;
		v->last = gdk_frame_clock_get_frame_time(gtk_widget_get_frame_clock(v->win->window));
		v->tick = gtk_widget_add_tick_callback(v->win->window, step, v, NULL);
	}
}

/* The password stands at the foot; the rest of the display belongs to the scene. */
static gboolean place(GtkOverlay *o, GtkWidget *child, GdkRectangle *r, gpointer data) {
	View *v = data;
	GtkRequisition n;
	int W = gtk_widget_get_allocated_width(GTK_WIDGET(o)), H = gtk_widget_get_allocated_height(GTK_WIDGET(o));
	if(child != v->win->window_box) return FALSE;
	gtk_widget_get_preferred_size(child, NULL, &n);
	r->width = MIN(n.width, W);
	r->height = MIN(n.height, H);
	r->x = (W - r->width) / 2;
	r->y = H - r->height;
	return TRUE;
}

/* -- what is said on it */
static gboolean beat(gpointer data) {
	(void)data;
	int n = line_now(), s = (int)seconds();
	if(n != S.sung) { S.sung = n; if(beside()) move(); }
	if(s != S.told) {
		S.told = s;
		for(guint i = 0; i < S.views->len; i++) {
			View *v = g_ptr_array_index(S.views, i);
			Plan p = plan(v);
			renew(v, &(Box){ p.bar.x, p.bar.y, BAR_W, KEYS_Y - 24 }, 0);
		}
	}
	if(++S.asked >= 50) { S.asked = 0; ask_position(); }       /* some players say nothing when somebody jumps in the song */
	return G_SOURCE_CONTINUE;
}

static void refresh(void) {
	for(guint i = 0; i < S.views->len; i++) {
		View *v = g_ptr_array_index(S.views, i);
		Plan p = plan(v);
		Box all = player(&p);
		renew(v, &all, 0);
	}
	if(S.there && S.runs && !S.clock) S.clock = g_timeout_add(100, beat, NULL);
	if(!(S.there && S.runs) && S.clock) { g_source_remove(S.clock); S.clock = 0; }
}

static void new_page(void) {
	for(guint i = 0; i < S.views->len; i++) { View *v = g_ptr_array_index(S.views, i); page_free(v); v->glide = v->sung = (Run){ 0, 0 }; }
}

/* -- what the player does not tell: the desktop looks for the words, once somebody wants to see them */
static void words_there(GObject *src, GAsyncResult *res, gpointer data) {
	GVariant *v = g_dbus_connection_call_finish(G_DBUS_CONNECTION(src), res, NULL);
	if(GPOINTER_TO_UINT(data) == S.song) {
		const char *t = "";
		if(v) g_variant_get(v, "(&s)", &t);
		S.seeking = FALSE;
		if(S.sure == SEEKING) S.sure = NO;
		read_words(t);
		S.sung = line_now();
		new_page();
		refresh();
		move();
	}
	if(v) g_variant_unref(v);
}

static void ask_words(void) {
	if(!S.bus || S.lines->len || S.sought == S.song || !S.title || !S.by) { if(!S.seeking && S.sure == SEEKING) S.sure = NO; return; }
	S.sought = S.song;
	S.seeking = TRUE;
	new_page();
	g_dbus_connection_call(S.bus, "org.ashrefos.Shell", "/org/ashrefos/Shell", "org.ashrefos.Shell", "Words", g_variant_new("(sssd)", S.title, S.by, S.album ? S.album : "", S.length),
	                       G_VARIANT_TYPE("(s)"), G_DBUS_CALL_FLAGS_NO_AUTO_START, 20000, NULL, words_there, GUINT_TO_POINTER(S.song));
}

/* -- hands */
static gboolean within(Box b, double x, double y) { return x >= b.x && y >= b.y && x <= b.x + b.w && y <= b.y + b.h; }

static int under(View *v, double x, double y) {
	Plan p = plan(v);
	x /= p.u;
	y /= p.u;
	if(!S.there) return HOT_NONE;
	if(within(p.cover, x, y)) return has_key(KEY_WORDS) ? HOT_COVER : HOT_NONE;
	if(!within(p.bar, x, y)) return HOT_NONE;
	double cx = x - p.bar.x, cy = y - p.bar.y;
	for(int k = 0; k < KEYS; k++) {
		double kx, ky;
		key_at(k, &kx, &ky);
		if(hypot(cx - kx, cy - ky) <= 22) return has_key(k) ? k : HOT_NONE;
	}
	if(S.length > 1 && fabs(cy - LINE_Y) < 11 && cx > LINE_X - 6 && cx < LINE_X + LINE_W + 6) return HOT_BAR;
	if(S.volume >= 0 && fabs(cy - KEYS_Y) < 18) return cx > LOUD_X - 5 && cx < LOUD_X + LOUD_W + 8 ? HOT_LOUD : cx > LOUD_X - 30 && cx < LOUD_X ? HOT_HUSH : HOT_NONE;
	return HOT_NONE;
}

static void set_hot(View *v, int hot, gboolean held) {
	if(v->hot == hot && v->held == held) return;
	v->hot = hot;
	v->held = held;
	Plan p = plan(v);
	renew(v, &p.bar, 2);
	GdkCursor *c = gdk_cursor_new_from_name(gtk_widget_get_display(v->back), hot == HOT_NONE ? "default" : "pointer");
	gdk_window_set_cursor(gtk_widget_get_window(v->back), c);
	if(c) g_object_unref(c);
}

/* -- how loud it is: the desktop sets it, and says how loud it has become */
static void show_volume(void) {
	for(guint i = 0; i < S.views->len; i++) {
		View *v = g_ptr_array_index(S.views, i);
		Plan p = plan(v);
		renew(v, S.there ? &p.bar : &p.pill, 4);
	}
	move();
}

static void volume_there(GObject *src, GAsyncResult *res, gpointer data) {
	(void)data;
	GVariant *v = g_dbus_connection_call_finish(G_DBUS_CONNECTION(src), res, NULL);
	int n = -1;
	gboolean muted = FALSE;
	S.asking = FALSE;
	if(v) { g_variant_get(v, "(ib)", &n, &muted); g_variant_unref(v); }
	if(S.hushing) { S.hushing = FALSE; S.wanted = -1; ask_volume("mute"); return; }
	if(S.wanted >= 0) {                                /* it has been changed again meanwhile: the newest counts, those between are left out */
		char *t = g_strdup_printf("=%d", S.wanted);
		S.wanted = -1;
		ask_volume(t);
		g_free(t);
		return;
	}
	S.volume = n;
	S.muted = muted;
	show_volume();
}

static void ask_volume(const char *what) {
	if(!S.bus || S.asking) return;
	S.asking = TRUE;
	g_dbus_connection_call(S.bus, "org.ashrefos.Shell", "/org/ashrefos/Shell", "org.ashrefos.Shell", "Volume", g_variant_new("(s)", what),
	                       G_VARIANT_TYPE("(ib)"), G_DBUS_CALL_FLAGS_NO_AUTO_START, 4000, NULL, volume_there, NULL);
}

static gboolean hush(gpointer data) { (void)data; S.quiet = 0; S.loud = FALSE; show_volume(); return G_SOURCE_REMOVE; }

static void show_loud(void) {
	S.loud = TRUE;
	if(S.quiet) g_source_remove(S.quiet);
	S.quiet = g_timeout_add(1300, hush, NULL);
	show_volume();
}

static void louder(int to) {                               /* seen at once, whatever the sound system takes */
	if(S.volume < 0) { ask_volume(""); return; }
	S.volume = CLAMP(to, 0, 100);
	S.muted = FALSE;
	S.wanted = S.volume;
	if(!S.asking) {
		char *t = g_strdup_printf("=%d", S.wanted);
		S.wanted = -1;
		ask_volume(t);
		g_free(t);
	}
	show_loud();
}

static void mute(void) {
	if(S.asking) S.hushing = !S.hushing;
	else ask_volume("mute");
	S.muted = !S.muted;
	show_loud();
}

static gboolean can_jump(void) { return S.can_seek && S.track && g_variant_is_object_path(S.track); }

/* The hand on one of the two lines. The song itself jumps when it is let go. */
static void slide(View *v, double x) {
	Plan p = plan(v);
	if(v->pulls == HOT_BAR) {
		S.position = S.length * CLAMP((x / p.u - p.bar.x - LINE_X) / LINE_W, 0, 1);
		S.since = g_get_monotonic_time();
		S.sung = line_now();
		renew(v, &p.bar, 2);
		if(beside()) move();
		return;
	}
	louder((int)round(100 * (x / p.u - p.bar.x - LOUD_X) / LOUD_W));
}

static gboolean on_wheel(GtkWidget *w, GdkEventScroll *e, View *v) {
	(void)w; (void)v;
	if(e->direction == GDK_SCROLL_UP) louder(S.volume + 5);
	else if(e->direction == GDK_SCROLL_DOWN) louder(S.volume - 5);
	else if(e->direction == GDK_SCROLL_SMOOTH) {
		S.wheel -= e->delta_y * 5;
		int n = (int)S.wheel;
		if(n) { S.wheel -= n; louder(S.volume + n); }
	}
	return TRUE;
}

/* The keys of the keyboard for sound, music and light; everything else goes to the password. */
static gboolean on_key(GtkWidget *w, GdkEventKey *e, gpointer data) {
	(void)w; (void)data;
	switch(e->keyval) {
	case GDK_KEY_AudioRaiseVolume: louder(S.volume + 5); return TRUE;
	case GDK_KEY_AudioLowerVolume: louder(S.volume - 5); return TRUE;
	case GDK_KEY_AudioMute: mute(); return TRUE;
	case GDK_KEY_AudioPlay: case GDK_KEY_AudioPause: if(S.there) press("PlayPause", NULL); return TRUE;
	case GDK_KEY_AudioNext: if(S.there) press("Next", NULL); return TRUE;
	case GDK_KEY_AudioPrev: if(S.there) press("Previous", NULL); return TRUE;
	case GDK_KEY_MonBrightnessUp: case GDK_KEY_MonBrightnessDown:
		if(S.bus) g_dbus_connection_call(S.bus, "org.ashrefos.Shell", "/org/ashrefos/Shell", "org.ashrefos.Shell", "Do", g_variant_new("(s)", e->keyval == GDK_KEY_MonBrightnessUp ? "brightness-up" : "brightness-down"),
		                                 NULL, G_DBUS_CALL_FLAGS_NO_AUTO_START, 4000, NULL, NULL, NULL);
		return TRUE;
	}
	return FALSE;
}

static gboolean on_motion(GtkWidget *w, GdkEventMotion *e, View *v) { (void)w; v->px = e->x; v->py = e->y; if(v->pulls) { slide(v, e->x); return FALSE; } set_hot(v, under(v, e->x, e->y), v->held); return FALSE; }
static gboolean on_leave(GtkWidget *w, GdkEventCrossing *e, View *v) { (void)w; (void)e; v->px = v->py = -1; set_hot(v, HOT_NONE, FALSE); return FALSE; }

static gboolean on_release(GtkWidget *w, GdkEventButton *e, View *v) {
	(void)w;
	if(v->pulls == HOT_BAR && can_jump()) press("SetPosition", g_variant_new("(ox)", S.track, (gint64)(seconds() * 1e6)));
	v->pulls = 0;
	set_hot(v, under(v, e->x, e->y), FALSE);
	return FALSE;
}

/* Whoever sends the words away does not want them the next time either. */
static char *wish(void) { return g_build_filename(g_get_user_runtime_dir(), "ashref-lock-no-words", NULL); }
static void keep_wish(void) {
	char *path = wish();
	if(S.wordy) g_unlink(path);
	else g_file_set_contents(path, "", 0, NULL);
	g_free(path);
}

static gboolean on_press(GtkWidget *w, GdkEventButton *e, View *v) {
	(void)w;
	if(e->button != 1 || e->type != GDK_BUTTON_PRESS) return FALSE;
	int k = under(v, e->x, e->y);
	set_hot(v, k, TRUE);
	if(k == HOT_LOUD || (k == HOT_BAR && can_jump())) { v->pulls = k; slide(v, e->x); return TRUE; }
	if(k == KEY_BACK) press("Previous", NULL);
	else if(k == KEY_PLAY) press("PlayPause", NULL);
	else if(k == KEY_NEXT) press("Next", NULL);
	else if(k == KEY_WORDS || k == HOT_COVER) {
		S.wordy = !beside();
		S.sure = S.wordy ? BY_HAND : NO;
		keep_wish();
		if(S.wordy) ask_words();
	} else if(k == HOT_HUSH) mute();
	else return FALSE;
	S.sung = line_now();
	refresh();
	move();
	return TRUE;
}

/* After a wrong password that is said in the place of the hint, not somewhere beside it. */
static void on_error(GObject *l, GParamSpec *s, gpointer data) {
	(void)s; (void)data;
	const char *said = gtk_label_get_text(GTK_LABEL(l));
	GList *all = gtk_container_get_children(GTK_CONTAINER(gtk_widget_get_parent(GTK_WIDGET(l))));
	for(GList *i = all; i; i = i->next) if(!g_strcmp0(gtk_widget_get_name(i->data), "hint")) gtk_widget_set_visible(i->data, !*said);
	g_list_free(all);
	if(!strcmp(said, "Login failed")) gtk_label_set_text(GTK_LABEL(l), "Wrong password. Try again");
}

/* What the reader for fingers has to say stands where the hint is. */
static void finger_says(const char *text, gboolean wrong) {
	for(guint n = 0; n < S.views->len; n++) {
		struct Window *w = ((View *)g_ptr_array_index(S.views, n))->win;
		gtk_label_set_text(GTK_LABEL(w->error_label), "");
		GList *all = gtk_container_get_children(GTK_CONTAINER(gtk_widget_get_parent(w->error_label)));
		for(GList *i = all; i; i = i->next) if(!g_strcmp0(gtk_widget_get_name(i->data), "hint")) {
			GtkStyleContext *c = gtk_widget_get_style_context(i->data);
			gtk_label_set_text(GTK_LABEL(i->data), text);
			(wrong ? gtk_style_context_add_class : gtk_style_context_remove_class)(c, "wrong");
		}
		g_list_free(all);
	}
}
static void finger_opens(void) { g_application_quit(g_application_get_default()); }      /* what the lock does after a right password: it opens as it ends */

static void on_time(GObject *l, GParamSpec *s, View *v) { (void)l; (void)s; renew(v, &(Box){ 0, 0, 4000, 224 }, 0); }

/* Whether the desktop is drawn by a graphics chip: the shell has noted it for all. */
static gboolean has_chip(void) {
	char *path = g_build_filename(g_get_user_runtime_dir(), "ashref-look", NULL), *text = NULL;
	gboolean soft = g_strcmp0(g_getenv("GSK_RENDERER"), "cairo") == 0;
	if(g_file_get_contents(path, &text, NULL, NULL)) soft = g_str_has_prefix(text, "software");
	g_free(text);
	g_free(path);
	return !soft && g_strcmp0(g_getenv("ASHREF_LOCK_CHIP"), "no");
}

/* gtklock asks PAM in a child it has forked, which ends with exit(). That runs what the graphics driver has left behind for the end of a program,
   and the driver then waits for its threads: in the child there are none, so it never ended, and the lock screen waited for its answer for good,
   after a right password too. The child therefore leaves at once, with the same answer. And should it hang for any other reason, it is ended
   after half a minute: the lock screen takes that for a wrong password, and the field can be used again. */
static void leave(int code, void *data) { (void)data; _exit(code); }
static void too_long(int n) { (void)n; _exit(EXIT_FAILURE); }
static void in_child(void) {
	sigset_t one;
	on_exit(leave, NULL);
	signal(SIGALRM, too_long);
	sigemptyset(&one);
	sigaddset(&one, SIGALRM);
	sigprocmask(SIG_UNBLOCK, &one, NULL);
	alarm(30);
}

void on_activation(struct GtkLock *lock, int id) {
	(void)lock;
	pthread_atfork(NULL, NULL, in_child);
	S.id = id;
	S.views = g_ptr_array_new();
	S.lines = g_array_new(FALSE, FALSE, sizeof(Line));
	g_array_set_clear_func(S.lines, line_free);
	S.mix = 1;
	S.sung = S.told = S.volume = S.wanted = -1;
	S.art = g_strdup("");
	char *path = wish();
	S.wordy = !g_file_test(path, G_FILE_TEST_EXISTS);
	g_free(path);
	finger_begin(finger_says, finger_opens);
	if(g_strcmp0(g_getenv("ASHREF_LOCK_MUSIC"), "no")) g_bus_get(G_BUS_TYPE_SESSION, NULL, bus_there, NULL);
}

void on_window_create(struct GtkLock *lock, struct Window *win) {
	(void)lock;
	View *v = g_new0(View, 1);
	v->win = win;
	v->hot = HOT_NONE;
	win->module_data[S.id] = v;
	g_ptr_array_add(S.views, v);
	v->rows = g_ptr_array_new();
	v->gone = g_array_new(FALSE, FALSE, sizeof(GLuint));
	v->chip = has_chip();
	if(v->chip) {
		v->back = gtk_gl_area_new();
		gtk_gl_area_set_auto_render(GTK_GL_AREA(v->back), FALSE);
		g_signal_connect(v->back, "realize", G_CALLBACK(on_realize), v);
		g_signal_connect(v->back, "render", G_CALLBACK(render), v);
	} else v->back = gtk_drawing_area_new();
	gtk_widget_set_size_request(v->back, 1, 1);
	gtk_widget_add_events(v->back, GDK_BUTTON_PRESS_MASK | GDK_BUTTON_RELEASE_MASK | GDK_POINTER_MOTION_MASK | GDK_LEAVE_NOTIFY_MASK | GDK_SCROLL_MASK | GDK_SMOOTH_SCROLL_MASK);
	g_signal_connect(v->back, "draw", G_CALLBACK(draw), v);
	g_signal_connect(v->back, "button-press-event", G_CALLBACK(on_press), v);
	g_signal_connect(v->back, "button-release-event", G_CALLBACK(on_release), v);
	g_signal_connect(v->back, "motion-notify-event", G_CALLBACK(on_motion), v);
	g_signal_connect(v->back, "leave-notify-event", G_CALLBACK(on_leave), v);
	g_signal_connect(v->back, "scroll-event", G_CALLBACK(on_wheel), v);
	g_signal_connect(win->window, "key-press-event", G_CALLBACK(on_key), NULL);
	atk_object_set_name(gtk_widget_get_accessible(v->back), "Time and music");
	GtkCssProvider *css = gtk_css_provider_new();
	gtk_css_provider_load_from_data(css, "window.np-own { background-image: none; background-color: #05070d; }", -1, NULL);       /* the scene covers it; if that ever fails, nothing shows through */
	gtk_style_context_add_provider(gtk_widget_get_style_context(win->window), GTK_STYLE_PROVIDER(css), GTK_STYLE_PROVIDER_PRIORITY_USER + 10);
	g_object_unref(css);
	g_object_ref(win->window_box);
	gtk_container_remove(GTK_CONTAINER(win->overlay), win->window_box);
	gtk_container_add(GTK_CONTAINER(win->overlay), v->back);
	gtk_overlay_add_overlay(GTK_OVERLAY(win->overlay), win->window_box);
	g_object_unref(win->window_box);
	g_object_set(win->window_box, "margin", 0, NULL);          /* place() says where it stands */
	g_signal_connect(win->overlay, "get-child-position", G_CALLBACK(place), v);
	gtk_widget_set_no_show_all(win->info_box, TRUE);           /* the scene draws the time in its place */
	gtk_widget_hide(win->info_box);
	g_signal_connect(win->clock_label, "notify::label", G_CALLBACK(on_time), v);
	g_signal_connect(win->date_label, "notify::label", G_CALLBACK(on_time), v);
	g_signal_connect(win->error_label, "notify::label", G_CALLBACK(on_error), NULL);
	g_signal_connect_after(win->input_field, "draw", G_CALLBACK(draw_hint), NULL);
	g_signal_connect_after(win->window, "realize", G_CALLBACK(on_window), v);
	g_signal_connect(win->window_box, "draw", G_CALLBACK(draw_kept), v);
	if(gtk_widget_get_realized(win->window)) on_window(win->window, v);
}

void on_window_destroy(struct GtkLock *lock, struct Window *win) {
	(void)lock;
	View *v = win->module_data[S.id];
	if(!v) return;
	if(v->tick) gtk_widget_remove_tick_callback(win->window, v->tick);
	if(v->own) g_source_remove(v->own);
	g_ptr_array_remove(S.views, v);
	win->module_data[S.id] = NULL;
	/* the parts die with the window; what draws them must not look at a view that is gone */
	GtkWidget *parts[] = { v->back, win->window, win->window_box, win->overlay, win->clock_label, win->date_label };
	for(guint i = 0; i < G_N_ELEMENTS(parts); i++) g_signal_handlers_disconnect_by_data(parts[i], v);
	if(v->wall) cairo_surface_destroy(v->wall);
	if(v->mist) cairo_surface_destroy(v->mist);
	if(v->kept) cairo_surface_destroy(v->kept);
	page_free(v);                                      /* what the chip holds goes with its window */
	g_ptr_array_unref(v->rows);
	g_array_unref(v->gone);
	g_free(v->now);
	g_free(v);
}
