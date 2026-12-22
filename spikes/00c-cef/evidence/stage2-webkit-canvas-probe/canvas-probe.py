import ctypes as c
gtk=c.CDLL("libgtk-3.so.0")
webkit=c.CDLL("libwebkit2gtk-4.1.so.0")
gtk.gtk_init_check.argtypes=[c.c_void_p,c.c_void_p]
gtk.gtk_init_check.restype=c.c_int
assert gtk.gtk_init_check(None,None)
gtk.gtk_window_new.argtypes=[c.c_int]; gtk.gtk_window_new.restype=c.c_void_p
gtk.gtk_window_set_title.argtypes=[c.c_void_p,c.c_char_p]
gtk.gtk_window_set_default_size.argtypes=[c.c_void_p,c.c_int,c.c_int]
gtk.gtk_container_add.argtypes=[c.c_void_p,c.c_void_p]
gtk.gtk_widget_show_all.argtypes=[c.c_void_p]
webkit.webkit_web_view_new.restype=c.c_void_p
webkit.webkit_web_view_load_html.argtypes=[c.c_void_p,c.c_char_p,c.c_char_p]
window=gtk.gtk_window_new(0)
gtk.gtk_window_set_title(window,b"Private WebKit canvas probe")
gtk.gtk_window_set_default_size(window,640,480)
view=webkit.webkit_web_view_new()
gtk.gtk_container_add(window,view)
gtk.gtk_widget_show_all(window)
webkit.webkit_web_view_load_html(view,b'''<!doctype html><html><body style="background:#121212;color:white">
<div style="background:lime;width:300px;height:80px">DOM green</div>
<canvas id="a" width="300" height="100"></canvas>
<canvas id="b" width="300" height="100"></canvas>
<script>
var a=document.getElementById("a").getContext("2d");
a.fillStyle="red"; a.fillRect(0,0,300,100);
var b=document.getElementById("b").getContext("2d",{willReadFrequently:true});
b.fillStyle="blue"; b.fillRect(0,0,300,100);
document.body.append("pixel "+a.getImageData(10,10,1,1).data.join(","));
</script></body></html>''', b"http://clipper.localhost/index.html")
gtk.gtk_main()
