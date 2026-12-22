use gtk::{glib, prelude::*};
use std::{
    cell::Cell,
    fs::File,
    io::{self, BufRead, BufReader},
    rc::Rc,
    time::{Duration, Instant},
};
use tao::{
    dpi::{LogicalPosition, LogicalSize},
    event::{Event, WindowEvent},
    event_loop::{ControlFlow, EventLoopBuilder},
    platform::unix::WindowExtUnix,
    window::WindowBuilder,
};

// All values exported by Linux smaps are in KiB.
fn memory_kib() -> io::Result<(u64, u64)> {
    let mut anonymous = None;
    let mut heap_rss = None;
    let mut line = String::new();
    let mut rollup = BufReader::new(File::open("/proc/self/smaps_rollup")?);
    while rollup.read_line(&mut line)? != 0 {
        if let Some(value) = line.strip_prefix("Anonymous:") {
            anonymous = value.split_whitespace().next().and_then(|n| n.parse().ok());
            break;
        }
        line.clear();
    }

    let mut smaps = BufReader::new(File::open("/proc/self/smaps")?);
    let mut in_heap = false;
    line.clear();
    while smaps.read_line(&mut line)? != 0 {
        if line.trim_end().ends_with("[heap]") {
            in_heap = true;
        } else if in_heap {
            if let Some(value) = line.strip_prefix("Rss:") {
                heap_rss = value.split_whitespace().next().and_then(|n| n.parse().ok());
                break;
            }
        }
        line.clear();
    }
    match (anonymous, heap_rss) {
        (Some(anonymous), Some(heap_rss)) => Ok((anonymous, heap_rss)),
        _ => Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "missing smaps fields",
        )),
    }
}

fn main() {
    let mut args = std::env::args().skip(1);
    let flow = match args.next().as_deref() {
        Some("poll") => ControlFlow::Poll,
        Some("wait") => ControlFlow::Wait,
        _ => panic!(
            "usage: tao-draw-repro poll|wait [seconds=310] [pace_ms=0] [requests_per_tick=0]"
        ),
    };
    let seconds: u64 = args.next().map(|s| s.parse().unwrap()).unwrap_or(310);
    let pace_ms: u64 = args.next().map(|s| s.parse().unwrap()).unwrap_or(0);
    let requests_per_tick: u64 = args.next().map(|s| s.parse().unwrap()).unwrap_or(0);
    assert!(seconds > 0 && args.next().is_none());

    let event_loop = EventLoopBuilder::<()>::with_user_event().build();
    let draws = Rc::new(Cell::new(0u64));
    let requests = Rc::new(Cell::new(0u64));
    let mut windows = Vec::new();
    for index in 0..3 {
        let window = WindowBuilder::new()
            .with_title(format!("Tao draw repro {index}"))
            .with_inner_size(LogicalSize::new(240, 180))
            .with_position(LogicalPosition::new(40 + index * 300, 80))
            .build(&event_loop)
            .unwrap();

        // Count the same TOP-LEVEL GTK draw signal that Tao connects to.
        let count = draws.clone();
        window.gtk_window().connect_draw(move |_, _| {
            count.set(count.get() + 1);
            glib::Propagation::Proceed
        });
        let canvas = gtk::DrawingArea::new();
        let frame = Cell::new(0u64);
        canvas.connect_draw(move |_, cr| {
            frame.set(frame.get() + 1);
            let shade = (frame.get() % 60) as f64 / 60.0;
            cr.set_source_rgb(shade, 0.3, 1.0 - shade);
            cr.paint().unwrap();
            glib::Propagation::Proceed
        });
        canvas.add_tick_callback(|widget, _| {
            widget.queue_draw();
            glib::ControlFlow::Continue
        });
        window
            .default_vbox()
            .unwrap()
            .pack_start(&canvas, true, true, 0);
        canvas.show();
        windows.push(window);
    }
    let windows = Rc::new(windows);
    // Optional explicit redraw load. These sends are counted separately from
    // GTK draw signals. The default animation makes no explicit requests.
    if requests_per_tick > 0 {
        let windows = windows.clone();
        let count = requests.clone();
        glib::timeout_add_local(Duration::from_millis(16), move || {
            for window in windows.iter() {
                for _ in 0..requests_per_tick {
                    window.request_redraw();
                    count.set(count.get() + 1);
                }
            }
            glib::ControlFlow::Continue
        });
    }

    // Wait only starts a Tao event cycle when an ordinary event is queued.
    // A small heartbeat guarantees periodic dispatch and timed termination.
    let proxy = event_loop.create_proxy();
    glib::timeout_add_local(Duration::from_secs(1), move || {
        proxy.send_event(()).unwrap();
        glib::ControlFlow::Continue
    });

    let start = Instant::now();
    let mut next_sample = Duration::ZERO;
    let mut received = 0u64;
    let mut cycles = 0u64;
    let mut cycle_redraws = 0u64;
    let mut max_cycle_redraws = 0u64;
    eprintln!("flow={flow:?} seconds={seconds} pace_ms={pace_ms} requests_per_tick={requests_per_tick} windows=3");
    println!("elapsed_s,draw_signals,explicit_requests,redraw_requested,cycles,max_redraws_per_cycle,anonymous_kib,heap_rss_kib");
    event_loop.run(move |event, _, control_flow| {
        *control_flow = flow;
        match event {
            Event::RedrawRequested(_) => {
                received += 1;
                cycle_redraws += 1;
            }
            Event::RedrawEventsCleared => {
                // Keep all three windows alive for the duration of the event loop.
                let _ = &windows;
                cycles += 1;
                max_cycle_redraws = max_cycle_redraws.max(cycle_redraws);
                cycle_redraws = 0;
                let elapsed = start.elapsed();
                if elapsed >= next_sample || elapsed.as_secs() >= seconds {
                    let (anonymous, heap) = memory_kib().expect("read /proc/self/smaps");
                    println!(
                        "{:.3},{},{},{received},{cycles},{max_cycle_redraws},{anonymous},{heap}",
                        elapsed.as_secs_f64(),
                        draws.get(),
                        requests.get()
                    );
                    next_sample = elapsed + Duration::from_secs(5);
                }
                if elapsed.as_secs() >= seconds {
                    *control_flow = ControlFlow::Exit;
                } else if pace_ms > 0 {
                    // Optional simulated callback work to constrain consumer throughput.
                    std::thread::sleep(Duration::from_millis(pace_ms));
                }
            }
            Event::WindowEvent {
                event: WindowEvent::CloseRequested,
                ..
            } => {
                *control_flow = ControlFlow::Exit;
            }
            _ => {}
        }
    });
}
