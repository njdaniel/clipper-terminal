# WebKitGTK 4.1 window churn reproducer

2026-12-21, `spike/00c-webkit-leak-repro`. Standalone investigation of the heap
accumulation described in [spike 00c, issue #11](../00c/README.md#shell-memory-growth-with-window-churn-11-2026-12-21-vdesk-diagnostic-not-check-10-results).

## Environment

| Component | Tested version |
| --- | --- |
| OS | Pop!_OS 24.04 LTS (Ubuntu 24.04 base), x86_64 |
| Kernel | `7.0.11-76070011-generic` |
| `libwebkit2gtk-4.1-0`, `libjavascriptcoregtk-4.1-0` | `2.52.6-0ubuntu0.24.04.2` |
| `libgtk-3-0t64` | `3.24.41-4ubuntu1.3` |
| `libglib2.0-0t64` | `2.80.0-6ubuntu3.10` |
| `libcairo2` | `1.18.0-3build1` |
| `libsoup-3.0-0` | `3.4.4-5ubuntu0.11` |
| Mesa EGL / DRI | `26.1.6-1pop0~1787580452~24.04~a5619ea` |
| `xvfb` | `2:21.1.12-1ubuntu1.9` |
| heaptrack | 1.5.0 |

The existing private vdesk harness starts Xvfb on `:96`, at 2560×1440×24,
with xfwm4 and its own D-Bus session. `vrun.sh` sets
`WEBKIT_DISABLE_DMABUF_RENDERER=1`, `LIBGL_ALWAYS_SOFTWARE=1`, and `NO_AT_BRIDGE=1`.
The runner also selects Mesa using `__EGL_VENDOR_LIBRARY_FILENAMES` because Xvfb
initially crashed inside NVIDIA's EGL library. All windows were opened on `:96`.

## Reproduce

On a system with development headers installed, the program can be compiled with
standard pkg-config flags.

```sh
gcc -g -O2 -Wall -Wextra repro.c $(pkg-config --cflags --libs webkit2gtk-4.1 gtk+-3.0) -o repro
```

On the test host, run from the repository root. No sudo or package installation
is required.

```sh
spikes/webkit-leak-repro/run.sh /home/nick/vms/clipper-0b/build-0c-wkrepro
```

The script downloads exact-version development and introspection packages with
`apt-get download` and extracts them with `dpkg-deb -x` into the ignored `.work/`
directory. GDK Pixbuf's matching development package `2.42.10+dfsg-3ubuntu3.3`
had been superseded in the apt index and was downloaded using Ubuntu's
[Launchpad archive](https://launchpad.net/ubuntu/+archive/primary/+files/libgdk-pixbuf-2.0-dev_2.42.10+dfsg-3ubuntu3.3_amd64.deb).
The C compiler uses the extracted headers and the existing system GLib headers,
and links directly to the installed GTK and WebKitGTK SONAMEs. `ldd` verifies
that the executable uses the system runtime libraries. No extracted runtime
libraries are on the loader path.

The runner starts the supplied `vdesk.sh` with `:96` and runs the following four
fresh UI processes through its `vrun.sh`, in order. Paths below are abbreviated
(`OUT` is the unique `.work/run.*` folder printed by the script). The first
recorded run is in `.work/run.W30wFw`.

```sh
# From spikes/webkit-leak-repro/, with the private vdesk running.
BUILD_DIR=/home/nick/vms/clipper-0b/build-0c-wkrepro
HT=/home/nick/tmp/claude-1000/s/885464975381/scratchpad/heaptrack-dl/root
VR=(../00c/harness/vdesk/vrun.sh "$BUILD_DIR")
"${VR[@]}" .work/repro 20 "$OUT/plain-20.maps"
"${VR[@]}" .work/repro 200 "$OUT/plain-200.maps"
"${VR[@]}" "$HT/usr/bin/heaptrack" --record-only -o "$OUT/ht-20" .work/repro 20 "$OUT/ht-20.maps"
"${VR[@]}" "$HT/usr/bin/heaptrack" --record-only -o "$OUT/ht-200" .work/repro 200 "$OUT/ht-200.maps"
LD_LIBRARY_PATH="$HT/usr/lib/x86_64-linux-gnu" "$HT/usr/bin/heaptrack_print" \
  -f "$OUT/ht-200.zst" -d "$OUT/ht-20.zst" -l 1 -a 0 -p 0 -T 0
```

`HT` defaults to the unpacked heaptrack location specified in the task. Set
`HEAPTRACK_ROOT` to use another unpacked copy and `WEBKIT_DEBUG_FILE` to use a
different path to the matching debug file. The script saves stdout, stderr,
per-window CSVs, the profiles and the in-process `/proc/self/maps` snapshots.
All larger raw material stays in `.work/`.

## Measurement

Each iteration creates a new `GtkWindow` and `WebKitWebView` with the default
WebKit context, adds the view to the window (the container takes ownership of
the floating reference), shows a 640×480 window, and loads a fixed small HTML
string using `webkit_web_view_load_html`. It waits for `WEBKIT_LOAD_FINISHED`
with a 30 s deadline, dispatches GTK events for a further 150 ms, destroys the
window (which destroys its child), then dispatches events for 250 ms before
sampling. A failed or timed-out load fails the run. A final two-second event
settle precedes process exit.

Each sample records the `Rss` field of the `[heap]` mapping in `/proc/self/smaps`,
`Anonymous` from `/proc/self/smaps_rollup`, and cumulative `g_object_weak_ref`
notifications for the view and window. Row zero is taken after `gtk_init` and
before the first view. The counters record GObject weak notifications during
disposal. The allocation profiles also establish which allocations were still
outstanding at exit. These are UI-process measurements. The heap RSS measures
resident pages (allocator capacity and residency both affect it), while heaptrack
measures tracked malloc-family allocations. `Anonymous` includes anonymous
mappings outside `[heap]`. X server and WebKit child-process memory are outside
these samples.

## Results

**Reproduced without Tauri.** In the unprofiled 200-window run the resident heap
rose by 4,012 KiB between cycles 20 and 200 (22.29 KiB per window). The equivalent
heaptrack differential was 18.52 KiB of outstanding allocations per added window.
Both are comparable in magnitude to the approximately 21.6 KiB/window estimate
from the shell investigation. Every public view and window produced its weak
notification before the sample following destruction.

### Resident memory and lifecycle counts

All memory columns are KiB. The four CSVs in [evidence/](evidence/) contain every
sample, including the pre-view baseline. Heaptrack itself adds resident memory,
which accounts for the higher profiled baseline and first-view footprint.

| Run | N | Heap RSS at 0 | Heap RSS at 20 | Heap RSS at end | Anonymous at 0 | Anonymous at 20 | Anonymous at end | Views / windows notified at end |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Plain | 20 | 400 | 2,844 | 2,844 | 6,556 | 21,480 | 21,480 | 20/20, 20/20 |
| Plain | 200 | 400 | 2,852 | 6,864 | 6,560 | 21,548 | 25,536 | 200/200, 200/200 |
| Heaptrack | 20 | 1,016 | 11,532 | 11,532 | 7,500 | 33,572 | 33,572 | 20/20, 20/20 |
| Heaptrack | 200 | 1,016 | 11,532 | 15,596 | 7,496 | 33,572 | 37,408 | 200/200, 200/200 |

Using cycle 20 as the warm-up cutoff, the plain 200-window run's endpoint slopes
are 22.29 KiB/window for `[heap]` RSS and 22.16 KiB/window for `Anonymous`.
Ordinary least-squares slopes over all 181 samples from cycle 20 through cycle
200 are 22.31 and 22.44 KiB/window, respectively. The profiled 200-window run's
heap RSS endpoint slope is 22.58 KiB/window.

### Heaptrack attribution

`heaptrack_print` reports 3.08 MB and 6.49 MB leaked at exit, using decimal
units and applying its default leak suppressions. The diff reports 3.41 MB.
The exact byte counts from the interpreted profiles before suppression are
shown below. The difference includes a 408-byte change in suppressions.

| N | Run duration (s) | Outstanding bytes before suppression |
| ---: | ---: | ---: |
| 20 | 17.50 | 3,078,420 |
| 200 | 168.10 | 6,492,567 |
| 180 extra | | 3,414,147 |

That is 18,967.48 bytes per additional window, or 18.52 KiB/window. Heaptrack's
reported leaks are allocations remaining at process exit, some of which may be
caches or process-lifetime allocations. Comparing two run lengths reduces the
influence of fixed startup costs. See [heaptrack-summary.txt](evidence/heaptrack-summary.txt).

The runtime WebKit library and the supplied Ubuntu debug file have identical
build IDs, `7e3b2f005c987eea7abf5c2dbd6e2c997ad9057e`. The offset-zero WebKit
mapping starts at `0x7fe608400000` in the 20-window process and `0x7ba581e00000`
in the 200-window process. Subtract each run's own base address from its WebKit
instruction pointers and resolve them with `addr2line -a -f -C -i -e "$DEBUG"`.
The representative [symbolization record](evidence/symbols.txt) includes the
mapping ranges and addresses.

`attribute.py` replays the interpreted heaptrack v3 allocation/free records to
obtain exact outstanding bytes by stack, then resolves WebKit frames via the
saved maps and matching symbols. Each outstanding allocation contributes to one
category. Both profiles are attributed independently before subtraction, so
ASLR differences do not affect the grouping. The full group totals are in
[attribution.tsv](evidence/attribution.tsv).

```sh
DEBUG=/home/nick/tmp/claude-1000/s/885464975381/scratchpad/wk-dbg/x/usr/lib/debug/.build-id/7e/3b2f005c987eea7abf5c2dbd6e2c997ad9057e.debug
./attribute.py "$DEBUG" "$OUT/ht-20.zst" "$OUT/ht-20.maps" \
    "$OUT/ht-200.zst" "$OUT/ht-200.maps" > "$OUT/attribution.tsv"
```

| Allocation stack contains / nearest WebKit frame | Extra bytes (200 − 20) | KiB per extra window |
| --- | ---: | ---: |
| `WebKit::KeyBindingTranslator::KeyBindingTranslator()` | 2,601,104 | 14.11 |
| No WebKit frame (includes GTK, GLib and GDK stacks) | 460,867 | 2.50 |
| `webkitWebViewUpdateSettings` (two extra blocks) | 196,608 | 1.07 |
| `_WebKitWebViewBasePrivate::_WebKitWebViewBasePrivate()` | 105,120 | 0.57 |
| `webkitWebViewBaseConstructed` | 50,400 | 0.27 |
| All other WebKit frames, net | 48 | <0.01 |
| **Total** | **3,414,147** | **18.52** |

The constructor of the hidden `GtkTextView` accounts for 76% of the growth.
Representative differential stacks from the main heaptrack output include:

| Allocation and WebKit caller (leaf → caller) | Extra blocks | Extra bytes |
| --- | ---: | ---: |
| `g_type_create_instance` → `KeyBindingTranslator` (creation of `GtkTextView`) | 180 | 123,840 |
| `g_type_create_instance` → GTK/Pango context creation → `KeyBindingTranslator` | 180 | 129,600 |
| `g_closure_new_simple` → `g_cclosure_new` → `g_signal_connect_data` → `KeyBindingTranslator` | 1,800 | 129,600 |
| `g_signal_connect_data` → `KeyBindingTranslator` | 1,800 | 100,800 |

A further 105,120 bytes are allocated through the private constructor (including
an 82,080-byte GLib signal-connection stack). GTK-only stacks include style
objects created while showing widgets. These stacks establish allocation sites,
while the lifetime experiment below tests the ownership hypothesis.

`PageClientImpl::accentColor()` did not appear among outstanding allocations in
either of these standalone profiles. `WebCore::GLDisplay::create` accounts for
113,723 outstanding bytes in each run, giving zero differential growth. This
minimal default-context workload reproduces the hidden-text-view leak. The
other sites seen in the Tauri workload may depend on the GTK theme, view/page
settings or WebKit process reuse; the present comparison leaves that question
open.

A repeat of all four runs using the final `run.sh` (`.work/run.6Mv3oP`)
produced the same 4,012 KiB plain heap RSS increase from cycle 20 to 200
(2,848 → 6,860 KiB), and a 3,414,955-byte heaptrack differential
(18.53 KiB/window). The `KeyBindingTranslator` delta was 2,611,344 bytes.
All public view and window weak notifications again arrived. See the
[repeat summary](evidence/repeat-summary.txt).

## Likely GTK3 fix

The release source corresponding to the installed build shows an ownership
imbalance. In `KeyBindingTranslator.cpp` around line 161 the constructor creates
its internal `GtkTextView` and connects its keybinding signals. The field is a
`GRefPtr<GtkWidget>` (see `KeyBindingTranslator.h`, around lines 41 and 53), which
sinks the initial floating reference and releases it when `invalidate()` clears
the pointer. `webkitWebViewBaseConstructed` in `WebKitWebViewBase.cpp` around
line 2338 also parents the text view to the web view, taking another reference.
GTK 3.24.41's implementation of `gtk_widget_set_parent` calls
`g_object_ref_sink(widget)`, and `gtk_widget_unparent` clears the parent and
calls `g_object_unref(widget)`.

`webkitWebViewBaseDispose`, around lines 847–879, explicitly unparents that
widget in the GTK4 branch. In the GTK3 branch it leaves the widget parented and
calls `invalidate()` before chaining to GTK's parent dispose function. The
GTK3 container's `destroy` handler uses `gtk_container_foreach`, which passes
`FALSE` for `include_internals` to the container's `forall` callback. WebKit's
callback only exposes the translator widget when `includeInternals` is true.
Clearing the translator pointer also removes it from subsequent internal-child
enumeration. Consequently the parent-owned reference can remain after the
translator-owned reference has been released.
The same file's existing GTK3 `webkitWebViewBaseContainerRemove` already
unparents the widget before invalidating the translator, demonstrating the
expected order of operations.

A candidate upstream fix is to unparent the GTK3 internal text view while the
translator still owns it, immediately before `invalidate()`. For example:

```cpp
#if !USE(GTK4)
    if (auto* widget = webView->priv->keyBindingTranslator.widget()) {
        if (gtk_widget_get_parent(widget))
            gtk_widget_unparent(widget);
    }
#endif
    webView->priv->keyBindingTranslator.invalidate();
```

The GTK4 path already performs the equivalent operation. WebKit bug 245384
fixed an earlier native-widget leak by making the widget a smart-pointer member.
The current source retains that member, and the additional reference from GTK
parenting explains why clearing the smart pointer alone can leave it alive.

Sources for the exact release:

- [KeyBindingTranslator.cpp](https://raw.githubusercontent.com/WebKit/WebKit/webkitgtk-2.52.6/Source/WebKit/UIProcess/gtk/KeyBindingTranslator.cpp)
- [KeyBindingTranslator.h](https://raw.githubusercontent.com/WebKit/WebKit/webkitgtk-2.52.6/Source/WebKit/UIProcess/gtk/KeyBindingTranslator.h)
- [GRefPtr.h](https://raw.githubusercontent.com/WebKit/WebKit/webkitgtk-2.52.6/Source/WTF/wtf/glib/GRefPtr.h)
- [WebKitWebViewBase.cpp](https://raw.githubusercontent.com/WebKit/WebKit/webkitgtk-2.52.6/Source/WebKit/UIProcess/API/gtk/WebKitWebViewBase.cpp)
- [PageClientImpl.cpp](https://raw.githubusercontent.com/WebKit/WebKit/webkitgtk-2.52.6/Source/WebKit/UIProcess/API/gtk/PageClientImpl.cpp)
- [GTK 3.24.41 gtkwidget.c](https://gitlab.gnome.org/GNOME/gtk/-/raw/3.24.41/gtk/gtkwidget.c)
- [GTK 3.24.41 gtkcontainer.c](https://gitlab.gnome.org/GNOME/gtk/-/raw/3.24.41/gtk/gtkcontainer.c)
- [WebKit bug 245384](https://bugs.webkit.org/show_bug.cgi?id=245384)

### Ownership experiment


The source hypothesis was tested using the unchanged installed libraries. A
small `LD_PRELOAD` [observer](diagnostics/observe-textview.c) registers a weak
notification on each object returned by `gtk_text_view_new` and logs its
reference count before `g_object_unref` when called for one of those objects.
In five ordinary cycles, `webkitWebViewBaseDispose` (return address offset
`0xf43dc4`, source line 879) releases each hidden text view with refcount 2.
None of the five text views produces a weak notification, even though all
five WebKit views and their windows do. A direct [GTK-only control](diagnostics/textview-control.c)
creates 20 independent `GtkTextView`s, sinks each floating reference and unrefs
it. All 20 produce weak notifications. Explicit destroy followed by unref also
produces 20/20.

The [diagnostic variant](diagnostics/unparent.patch) calls `gtk_container_forall`
on the web view before `gtk_widget_destroy(window)`, and unparents the internal
`GtkTextView` while it is still held by `KeyBindingTranslator`. The callback
checks its type and parent. This mimics releasing the parent-owned reference
without rebuilding WebKit. The observer now sees refcount 1 on each of the five
final unrefs and all five text views produce weak notifications. See the
[refcount records](evidence/textview-lifecycle.txt).

The variant was also profiled in two fresh processes (20 and 200 windows).
These runs omit the observer to avoid instrumentation overhead. Every load
completed, and all public view and window weak notifications arrived.

| Variant | Outstanding bytes (20) | Outstanding bytes (200) | Difference | Constructor delta |
| --- | ---: | ---: | ---: | ---: |
| Original | 3,078,420 | 6,492,567 | +3,414,147 | +2,601,104 |
| Unparent internal text view | 2,695,187 | 2,694,277 | −910 | 0 |

In the unparented 200-window run, the profiled heap RSS was 11,160 KiB at cycle
20 and 11,216 KiB at cycle 200 (0.31 KiB/window endpoint slope), against
22.58 KiB/window for the original profiled run. Anonymous memory rose only
92 KiB over those 180 windows. The nearly identical allocation totals and
the text view's weak notifications support the missing-unparent explanation.
They also suggest that the growing GTK-only and other WebKit stacks are largely
secondary allocations associated with that retained widget. A rebuilt WebKit
with the actual disposal change has yet to be tested.

Evidence for the control consists of the per-cycle CSVs
([20](evidence/unparent-ht-20.csv), [200](evidence/unparent-ht-200.csv)),
[heaptrack summary](evidence/unparent-heaptrack-summary.txt), and
[exact attribution](evidence/unparent-attribution.tsv).

To repeat the diagnostic variant after `run.sh` has extracted the packages,
change to `spikes/webkit-leak-repro/` and compile with the same headers and
system libraries. The original program is preserved.

```sh
patch -o .work/repro-unparent.c repro.c < diagnostics/unparent.patch
includes=()
for dir in .work/root/usr/include/*; do includes+=(-I"$dir"); done
cflags=$(pkg-config --cflags gio-2.0)
libs=$(pkg-config --libs gio-2.0)
gcc -g -O2 "${includes[@]}" $cflags .work/repro-unparent.c -o .work/repro-unparent \
    -l:libwebkit2gtk-4.1.so.0 -l:libgtk-3.so.0 $libs
gcc -g -O2 -shared -fPIC "${includes[@]}" $cflags diagnostics/observe-textview.c \
    -o .work/observe.so -ldl -l:libgtk-3.so.0 $libs
gcc -g -O2 "${includes[@]}" $cflags diagnostics/textview-control.c \
    -o .work/textview-control -l:libgtk-3.so.0 $libs
```

With the private `vdesk.sh` session running on `:96` as described in the runner,
execute the probes through `vrun.sh`. The observer is intentionally limited to
short, GTK UI-thread runs (up to 512 tracked text views).

```sh
VR=(../00c/harness/vdesk/vrun.sh /home/nick/vms/clipper-0b/build-0c-wkrepro)
"${VR[@]}" .work/textview-control
"${VR[@]}" env LD_PRELOAD="$PWD/.work/observe.so" .work/repro 5 .work/observe.maps
"${VR[@]}" env LD_PRELOAD="$PWD/.work/observe.so" .work/repro-unparent 5 .work/unparent-observe.maps
for n in 20 200; do
    "${VR[@]}" "$HT/usr/bin/heaptrack" --record-only -o "$PWD/.work/unparent-ht-$n" \
        .work/repro-unparent "$n" ".work/unparent-ht-$n.maps"
done
```

The control profiles can be printed and attributed using the same commands as
above, with the `unparent-ht-*` filenames.

## DRAFT bug report (not filed)

**Title:** [GTK3] WebKitWebView disposal leaves a parent reference to the KeyBindingTranslator GtkTextView

**Environment:** WebKitGTK 2.52.6 (`libwebkit2gtk-4.1-0` Ubuntu noble updates
`2.52.6-0ubuntu0.24.04.2`), GTK 3.24.41, GLib 2.80.0, x86_64 Linux
(Pop!_OS 24.04 LTS, Ubuntu 24.04-based). Reproduced on Xvfb with software Mesa,
`WEBKIT_DISABLE_DMABUF_RENDERER=1`, and `NO_AT_BRIDGE=1`.

**Steps to reproduce**

1. Compile the attached `repro.c` against GTK3 and WebKitGTK 4.1.

   ```sh
   gcc -g -O2 repro.c $(pkg-config --cflags --libs gtk+-3.0 webkit2gtk-4.1) -o repro
   ```

2. On a private X display, run `./repro 20 small.maps` and `./repro 200 big.maps`
   in separate processes. Each iteration opens and displays a window containing
   a fresh web view, loads a constant HTML string, waits for load completion,
   destroys the window, and samples the UI process after dispatching events.
3. Optionally profile each run with `heaptrack --record-only -o small ./repro 20 small.maps`
   and `heaptrack --record-only -o big ./repro 200 big.maps`. Compare the
   profiles using `heaptrack_print -f big.zst -d small.zst -l 1 -a 0 -p 0 -T 0`.

**Expected behavior:** after warm-up, repeated creation and destruction of the
same window and HTML should allow the per-view GTK allocations to be released.
The UI process should approach a steady heap footprint.

**Observed behavior:** the unprofiled 200-cycle run's `[heap]` RSS is 2,852 KiB
at cycle 20 and 6,864 KiB at cycle 200, an increase of 22.29 KiB/window. All
200 web views and all 200 windows produce GObject weak notifications. The
heaptrack 20→200 differential is +3,414,147 bytes before suppressions, or
18.52 KiB/window. The largest contribution (2,601,104 bytes, 76%) has a
`WebKit::KeyBindingTranslator::KeyBindingTranslator()` call frame and includes
one extra `GtkTextView` instance per window, associated GTK styles, buffers,
and signal objects. Ubuntu's debug symbols match build ID
`7e3b2f005c987eea7abf5c2dbd6e2c997ad9057e`.

**Suspected cause:** `webkitWebViewBaseConstructed` parents the translator's
native GTK widget to the web view. GTK3 `webkitWebViewBaseDispose` clears the
translator's GRefPtr via `invalidate()` before GTK container disposal, but
omits the explicit unparent performed by the GTK4 path. GTK3's container
destruction iterates ordinary children and skips internal children, leaving
the extra parent-owned reference outstanding. An `LD_PRELOAD` widget observer
records final unrefs with refcount 2 at `webkitWebViewBaseDispose`, and shows
0/5 native GtkTextView weak notifications in five ordinary cycles.

In an otherwise identical diagnostic variant, we explicitly unparented the
internal GtkTextView before closing its window, retaining the translator's
reference until WebKit disposes it. All five observed text views then produced
weak notifications and their final unrefs had refcount 1. The variant's 20→200
heaptrack differential was −910 bytes before suppressions, versus +3,414,147
bytes in the original program. The unparenting experiment strongly suggests
that GTK3 should release the widget's parent reference before invalidating the
translator, as the GTK4 path already does. A candidate WebKit source change
would put the GTK3 `gtk_widget_unparent` immediately before `invalidate()`.

The related earlier leak was reported in [WebKit bug 245384](https://bugs.webkit.org/show_bug.cgi?id=245384).

**Attachments for eventual submission:** `repro.c`, the small per-cycle CSVs,
heaptrack summary, symbolization and attribution records, `unparent.patch` and
text view lifecycle probe evidence. Raw profiles and maps are retained locally
under `.work/` in this worktree.
