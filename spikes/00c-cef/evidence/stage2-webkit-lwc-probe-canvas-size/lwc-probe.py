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
import sys
from pathlib import Path
vendor=Path(sys.argv[1]).read_text()
mode=sys.argv[2]
wrapper="" if mode!="fallback" else """<script>const NativeRO=window.ResizeObserver;
window.ResizeObserver=class extends NativeRO{
 observe(target,options){if(options?.box==='device-pixel-content-box')throw new Error('diagnostic fallback');
 return super.observe(target,options);}
};</script>"""
html="""<!doctype html><html><body style="background:#181818;color:white">
<div id="chart" style="width:600px;height:350px;"></div>
<div id="status">starting</div>"""+wrapper+"<script>"+vendor+"</script>"+"""
<script>
var ro='no callback', output=document.getElementById('status');
window.addEventListener('error',e=>{output.textContent='error: '+e.message+' '+e.filename+':'+e.lineno;});
function inspect(){output.textContent+='; RO '+ro+'; canvas '+[...document.querySelectorAll('canvas')].map(c=>c.width+'x'+c.height+'/'+c.clientWidth+'x'+c.clientHeight).join(' ');}
setTimeout(inspect,2000);
output.textContent='before chart';
try {
try {new ResizeObserver(entries=>{ro=JSON.stringify(entries.map(e=>({
  device:e.devicePixelContentBoxSize&&Array.from(e.devicePixelContentBoxSize,x=>[x.inlineSize,x.blockSize]),
  content:[e.contentRect.width,e.contentRect.height]})))}).observe(document.body,{box:'device-pixel-content-box'});}
catch(e) {ro=String(e)}
const chart=LightweightCharts.createChart(document.getElementById('chart'),{autoSize:true});
const line=chart.addSeries(LightweightCharts.LineSeries,{color:'#00aa11'});
line.setData(Array.from({length:100},(_,i)=>({time:1700000000+60*i,value:20+Math.sin(i/8)*5+i/15})));
chart.timeScale().fitContent();
output.textContent='chart fit done';
} catch(e){output.textContent='caught '+e.toString();}
</script></body></html>"""
webkit.webkit_web_view_load_html(view,html.encode(),b"http://clipper.localhost/index.html")
gtk.gtk_main()
