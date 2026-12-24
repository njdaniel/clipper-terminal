Still reproducible with **WebKitGTK 2.52.6** (Ubuntu 24.04 package 2.52.6-0ubuntu0.24.04.2, GTK 3.24.41, GLib 2.80.0, x86_64). Some measurements and a placement for the fix follow.

**Reproducer** (plain C, no other toolkit): open a GtkWindow holding a fresh WebKitWebView, load a constant HTML string, wait for load-finished, destroy the window, dispatch events, sample `/proc/self/smaps`. Run on Xvfb with software Mesa, `WEBKIT_DISABLE_DMABUF_RENDERER=1`, `NO_AT_BRIDGE=1`.

- 200 windows: `[heap]` RSS goes from 2,852 KiB at window 20 to 6,864 KiB at window 200, i.e. **22.3 KiB per window** (least-squares slope 22.3 KiB). All 200 WebKitWebViews and all 200 windows deliver their weak notifications, so the views themselves are finalized.
- heaptrack 20→200 differential: +3,414,147 bytes (18.5 KiB/window). 76% of it (2,601,104 bytes) is under `WebKit::KeyBindingTranslator::KeyBindingTranslator()`: one extra GtkTextView per window, plus its style contexts, buffer and signal objects.
- An `LD_PRELOAD` observer on the translator's GtkTextView: 0 of 5 got a weak notification. The final unref inside `webkitWebViewBaseDispose` runs with refcount 2, and the parent's reference is never dropped.

**The cause, as described in comment 0:** `webkitWebViewBaseConstructed` calls `gtk_widget_set_parent()` on the translator's widget (ref_sink). In the GTK3 branch, `webkitWebViewBaseDispose` calls `keyBindingTranslator.invalidate()` but never unparents the widget. GTK3's container destroy uses `gtk_container_foreach()`, which does not include internal children, so the parent-owned reference is never released. The GTK4 branch does unparent it, and the GTK3 `webkitWebViewBaseContainerRemove` already unparents before invalidating.

On comment 1: `gtk_widget_destroy()` would not reach this widget through the container either, for the same reason (internal child). Unparenting it explicitly, while the translator still holds its reference, does fix it. In a variant of the reproducer that calls `gtk_widget_unparent()` on that GtkTextView before destroying the window:
- all 5 observed text views were finalized, with the final unref at refcount 1;
- the heaptrack 20→200 differential went from +3,414,147 bytes to **−910 bytes**.

**Suggested change** in the GTK3 branch of `webkitWebViewBaseDispose`, just before `invalidate()`:

```cpp
#if !USE(GTK4)
    if (auto* widget = webView->priv->keyBindingTranslator.widget()) {
        if (gtk_widget_get_parent(widget))
            gtk_widget_unparent(widget);
    }
#endif
    webView->priv->keyBindingTranslator.invalidate();
```

Applications can work around it today by unparenting the internal GtkTextView child, found with `gtk_container_forall()`, before destroying the view. A Tauri app shipping that workaround saw its per-window growth drop from about 25 KiB to about 3.6 KiB.

Reproducer source, CSVs, heaptrack summaries and the observer: https://github.com/njdaniel/clipper-terminal/tree/spike/00c-webkit-leak-repro/spikes/webkit-leak-repro
