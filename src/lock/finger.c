/* The lock screen opened with a finger. The reader works beside the field: whoever wants to type does, and nobody waits for the other.

   The finger is compared by the system's own service (fprintd), in many readers by the chip in the reader itself. This part only hears yes or no. It
   believes that from nobody but the service: the name on the system's bus belongs to it alone, and GIO takes signals only from its owner. A wrong
   finger is told, and after MISSES of them only the password opens. Nothing of this is asked where there is no reader, or no finger was added.

   There is no way round the password in it: if this part fails, the field is still there. */
#include <gtk/gtk.h>
#include <gio/gio.h>
#include <string.h>
#include "finger.h"

#define BUS "net.reactivated.Fprint"
#define DEVICE BUS ".Device"
enum { MISSES = 5, SOON = 700, LATER = 3000 };

static struct {
	GDBusConnection *bus;                                       /* held to the end: what is still to be said must go out */
	GDBusProxy *device;
	void (*say)(const char *text, gboolean wrong);
	void (*open)(void);
	gboolean claimed, over, known;
	int misses, faults;
	guint again;
} F;

static void begin(void);
static void look(void);

static void plan(guint wait) {
	if(F.over || F.again) return;
	F.again = g_timeout_add_once(wait, (GSourceOnceFunc)begin, NULL);
}

/* The next try asks for the reader anew: one that has started itself again comes back under another name. */
static void forget(void) {
	if(!F.device) return;
	g_signal_handlers_disconnect_by_data(F.device, &F);
	g_clear_object(&F.device);
	F.claimed = FALSE;
}

/* A call whose answer changes nothing. */
static void tell(const char *method) { g_dbus_proxy_call(F.device, method, NULL, G_DBUS_CALL_FLAGS_NONE, 5000, NULL, NULL, NULL); }

static void lost(const char *what, GError *e) {
	g_clear_handle_id(&F.again, g_source_remove);               /* the service may have gone meanwhile, and a try is planned already */
	if(F.faults++ == 0) g_message("fingerprint: %s: %s", what, e ? e->message : "");
	g_clear_error(&e);
	forget();
	plan(F.faults > 5 ? 3 * LATER : F.faults > 1 ? LATER : SOON);                    /* another program holds the reader, or it has just woken up */
}

static void started(GObject *o, GAsyncResult *r, gpointer d) {
	(void)d;
	GError *e = NULL;
	GVariant *v = g_dbus_proxy_call_finish(G_DBUS_PROXY(o), r, &e);
	if(!v) {
		if(F.claimed) tell("Release");
		F.claimed = FALSE;
		lost("it doesn't start", e);
		return;
	}
	g_variant_unref(v);
	F.faults = 0;
	if(!F.misses) F.say("Enter your password or use your finger", FALSE);
}

static void claimed(GObject *o, GAsyncResult *r, gpointer d) {
	(void)d;
	GError *e = NULL;
	GVariant *v = g_dbus_proxy_call_finish(G_DBUS_PROXY(o), r, &e);
	if(!v) { lost("it is in use", e); return; }
	g_variant_unref(v);
	F.claimed = TRUE;
	g_dbus_proxy_call(F.device, "VerifyStart", g_variant_new("(s)", "any"), G_DBUS_CALL_FLAGS_NONE, 10000, NULL, started, NULL);
}

static void begin(void) {
	F.again = 0;
	if(F.over) return;
	if(!F.device) look();
	else if(F.claimed) g_dbus_proxy_call(F.device, "VerifyStart", g_variant_new("(s)", "any"), G_DBUS_CALL_FLAGS_NONE, 10000, NULL, started, NULL);
	else g_dbus_proxy_call(F.device, "Claim", g_variant_new("(s)", ""), G_DBUS_CALL_FLAGS_NONE, 10000, NULL, claimed, NULL);
}

static void let_go(void) {
	tell("VerifyStop");
	tell("Release");
	F.claimed = FALSE;
}

static void on_said(GDBusProxy *p, const char *sender, const char *name, GVariant *args, gpointer d) {
	(void)p; (void)sender; (void)d;
	const char *result;
	gboolean done;
	if(F.over || !F.claimed || strcmp(name, "VerifyStatus") || !g_variant_is_of_type(args, G_VARIANT_TYPE("(sb)"))) return;
	g_variant_get(args, "(&sb)", &result, &done);
	if(!strcmp(result, "verify-match")) {
		F.over = TRUE;
		let_go();
		g_dbus_connection_flush_sync(g_dbus_proxy_get_connection(F.device), NULL, NULL);
		F.open();
		return;
	}
	if(!strcmp(result, "verify-no-match")) {
		if(++F.misses >= MISSES) {
			F.over = TRUE;
			let_go();
			F.say("Too many tries. Enter your password", TRUE);
			return;
		}
		F.say("Finger not recognised. Try again", TRUE);
	} else if(!strcmp(result, "verify-disconnected") || !strcmp(result, "verify-unknown-error")) {
		let_go();
		forget();
		plan(LATER);
		return;
	} else F.say("Lay your finger on it once more", FALSE);         /* too short, not in the middle, too quick */
	if(done) {
		tell("VerifyStop");
		plan(SOON);
	}
}

/* The service has ended or was started anew: what was asked of the old one is gone. */
static void on_owner(GObject *o, GParamSpec *s, gpointer d) {
	(void)s; (void)d;
	char *who = g_dbus_proxy_get_name_owner(G_DBUS_PROXY(o));
	gboolean gone = !who && F.claimed;
	g_free(who);
	if(gone) {
		F.claimed = FALSE;
		plan(LATER);
	}
}

/* No reader, or none with a finger. That is the end of it, unless one was there a moment ago: then it is just coming back. */
static void missing(void) {
	forget();
	if(F.known && F.faults++ < 20) plan(LATER);
}

static void listed(GObject *o, GAsyncResult *r, gpointer d) {
	(void)d;
	GVariant *v = g_dbus_proxy_call_finish(G_DBUS_PROXY(o), r, NULL);     /* an error is the usual answer where no finger was added */
	if(!v) { missing(); return; }
	GVariant *all = g_variant_get_child_value(v, 0);
	if(g_variant_n_children(all)) {
		g_signal_connect(F.device, "g-signal", G_CALLBACK(on_said), &F);
		g_signal_connect(F.device, "notify::g-name-owner", G_CALLBACK(on_owner), &F);
		F.known = TRUE;
		begin();
	}
	g_variant_unref(all);
	g_variant_unref(v);
}

static void device_there(GObject *o, GAsyncResult *r, gpointer d) {
	(void)o; (void)d;
	if(!(F.device = g_dbus_proxy_new_for_bus_finish(r, NULL))) missing();
	else g_dbus_proxy_call(F.device, "ListEnrolledFingers", g_variant_new("(s)", ""), G_DBUS_CALL_FLAGS_NONE, 10000, NULL, listed, NULL);
}

static void found(GObject *o, GAsyncResult *r, gpointer d) {
	(void)d;
	GVariant *v = g_dbus_connection_call_finish(G_DBUS_CONNECTION(o), r, NULL);
	if(!v) { missing(); return; }                               /* no reader in this computer */
	const char *path;
	g_variant_get(v, "(&o)", &path);
	g_dbus_proxy_new_for_bus(G_BUS_TYPE_SYSTEM, G_DBUS_PROXY_FLAGS_DO_NOT_LOAD_PROPERTIES, NULL, BUS, path, DEVICE, NULL, device_there, NULL);
	g_variant_unref(v);
}

static void bus_there(GObject *o, GAsyncResult *r, gpointer d) {
	(void)o; (void)d;
	GDBusConnection *bus = g_bus_get_finish(r, NULL);
	if(!bus) return;
	g_clear_object(&F.bus);
	F.bus = bus;
	g_dbus_connection_call(bus, BUS, "/net/reactivated/Fprint/Manager", BUS ".Manager", "GetDefaultDevice", NULL, G_VARIANT_TYPE("(o)"), G_DBUS_CALL_FLAGS_NONE,
		10000, NULL, found, NULL);
}

static void look(void) { g_bus_get(G_BUS_TYPE_SYSTEM, NULL, bus_there, NULL); }

void finger_begin(void (*say)(const char *, gboolean), void (*open)(void)) {
	F.say = say;
	F.open = open;
	look();
}
