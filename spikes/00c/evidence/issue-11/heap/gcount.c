/* LD_PRELOAD: count created / destroyed / finalized WebKitWebView and GtkWindow objects; print on SIGUSR2. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <glib-object.h>
#include <glib-unix.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
enum { WV, WIN, UCM, NT };
static const char *tn[NT] = {"WebKitWebView", "GtkWindow", "WebKitUserContentManager"};
static int created[NT], destroyed[NT], finalized[NT];
static int kind(GType t) {
  for (int i = 0; i < NT; i++) { GType k = g_type_from_name(tn[i]); if (k && g_type_is_a(t, k)) return i; }
  return -1;
}
static void on_fin(gpointer data, GObject *where) { finalized[GPOINTER_TO_INT(data)]++; }
static void on_destroy(gpointer obj, gpointer data) { destroyed[GPOINTER_TO_INT(data)]++; }
GObject *g_object_new_with_properties(GType t, guint n, const char *names[], const GValue values[]) {
  static GObject *(*real)(GType, guint, const char *[], const GValue[]);
  if (!real) real = dlsym(RTLD_NEXT, "g_object_new_with_properties");
  GObject *o = real(t, n, names, values);
  int k = kind(t);
  if (k >= 0 && o) {
    created[k]++;
    g_object_weak_ref(o, on_fin, GINT_TO_POINTER(k));
    if (g_signal_lookup("destroy", G_OBJECT_TYPE(o)))
      g_signal_connect(o, "destroy", G_CALLBACK(on_destroy), GINT_TO_POINTER(k));
  }
  return o;
}
static gboolean dump(gpointer u) {
  const char *p = g_getenv("GCOUNT_OUT"); FILE *f = fopen(p ? p : "/dev/stderr", "a");
  for (int i = 0; i < NT; i++) fprintf(f, "%s created=%d destroyed=%d finalized=%d  ", tn[i], created[i], destroyed[i], finalized[i]);
  fprintf(f, "\n"); fclose(f); return G_SOURCE_CONTINUE;
}
__attribute__((constructor)) static void init(void) { g_unix_signal_add(SIGUSR2, dump, NULL); }
