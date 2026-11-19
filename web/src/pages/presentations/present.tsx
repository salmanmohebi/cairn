/**
 * Present mode (SPEC-V2 P.2; research notes "Present mode and presenter view").
 *
 * - Audience view: the slide fills the screen (letterboxed), full screen with F, the cursor hides
 *   after 2 s, the screen stays on (Wake Lock), the slide number is in the URL hash (#7).
 * - Keys (clickers send PageUp/PageDown and b or .): → Space PageDown Enter ↓ = next; ← PageUp
 *   Backspace ↑ = back; Home/End; a number + Enter = go to that slide; F full screen; P presenter
 *   view; O overview; B or . black screen; W white screen; T reset the timer; ? help; Esc = stop.
 * - Presenter view: a second window (same origin) synced with BroadcastChannel: current slide,
 *   next slide, notes (A− / A+), time used against the planned minutes, clock, "slide 7 / 14".
 *   If the browser blocks the pop-up, the presenter view opens in this tab with a button to open
 *   the audience window.
 */
import clsx from "clsx";
import { ChevronLeft, ChevronRight, Grid3x3, HelpCircle, Maximize, MonitorPlay, Pause, Play, RotateCcw, Square, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import type { MarpDeck } from "./marp";
import { MarpSlide } from "./MarpSlide";

type Blank = null | "black" | "white";
type Msg = { type: "go"; index: number } | { type: "blank"; value: Blank } | { type: "hello" } | { type: "state"; index: number; blank: Blank } | { type: "bye" };

/** Sync two windows of the same deck (audience and presenter) with no server. */
function useDeckChannel(name: string | undefined, onMsg: (m: Msg) => void) {
  const ref = useRef<BroadcastChannel | null>(null);
  const handler = useRef(onMsg);
  handler.current = onMsg;
  useEffect(() => {
    if (!name || typeof BroadcastChannel === "undefined") return;
    const ch = new BroadcastChannel(name);
    ch.onmessage = (e: MessageEvent<Msg>) => handler.current(e.data);
    ref.current = ch;
    return () => {
      ch.close();
      ref.current = null;
    };
  }, [name]);
  return useCallback((m: Msg) => ref.current?.postMessage(m), []);
}

function useWakeLock(on: boolean) {
  useEffect(() => {
    if (!on) return;
    type Sentinel = { release: () => Promise<void> };
    const nav = navigator as Navigator & { wakeLock?: { request: (t: "screen") => Promise<Sentinel> } };
    let lock: Sentinel | null = null;
    let stop = false;
    const get = () =>
      nav.wakeLock
        ?.request("screen")
        .then((l) => {
          if (stop) void l.release();
          else lock = l;
        })
        .catch(() => undefined);
    void get();
    const onVis = () => document.visibilityState === "visible" && void get();
    document.addEventListener("visibilitychange", onVis);
    return () => {
      stop = true;
      document.removeEventListener("visibilitychange", onVis);
      void lock?.release().catch(() => undefined);
    };
  }, [on]);
}

function fmtTime(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return (h ? `${h}:${String(m).padStart(2, "0")}` : String(m)) + ":" + String(sec).padStart(2, "0");
}

function isTyping(e: KeyboardEvent): boolean {
  const t = e.target as HTMLElement | null;
  return !!t && (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName));
}

export const KEY_HELP: [string, string][] = [
  ["→  Space  PageDown  Enter", "Next slide"],
  ["←  PageUp  Backspace", "Previous slide"],
  ["Home / End", "First / last slide"],
  ["3 then Enter", "Go to slide 3"],
  ["F", "Full screen"],
  ["P", "Presenter view (second window)"],
  ["O", "Overview of all slides"],
  ["B or .", "Black screen"],
  ["W", "White screen"],
  ["T", "Reset the timer"],
  ["?", "This help"],
  ["Esc", "Stop presenting"],
];

/** Navigation keys shared by both views. Returns true when the key was used. */
function useKeys(opts: {
  count: number;
  setIndex: (fn: (i: number) => number) => void;
  onExit: () => void;
  extra: (key: string) => boolean;
}) {
  const typed = useRef("");
  const { count, setIndex, onExit, extra } = opts;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e) || e.metaKey || e.ctrlKey || e.altKey) return;
      const k = e.key;
      if (/^[0-9]$/.test(k)) {
        typed.current = (typed.current + k).slice(-4);
        return;
      }
      if (k === "Enter" && typed.current) {
        const n = Number(typed.current);
        typed.current = "";
        if (n >= 1) setIndex(() => Math.min(count - 1, n - 1));
        e.preventDefault();
        return;
      }
      typed.current = "";
      if (["ArrowRight", "ArrowDown", "PageDown", " ", "Enter"].includes(k)) setIndex((i) => Math.min(count - 1, i + 1));
      else if (["ArrowLeft", "ArrowUp", "PageUp", "Backspace"].includes(k)) setIndex((i) => Math.max(0, i - 1));
      else if (k === "Home") setIndex(() => 0);
      else if (k === "End") setIndex(() => count - 1);
      else if (k === "Escape") onExit();
      else if (!extra(k)) return;
      e.preventDefault();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [count, setIndex, onExit, extra]);
}

/** The letterboxed slide box for the screen size. */
function Stage({ deck, index, dark, blank }: { deck: MarpDeck; index: number; dark?: boolean; blank: Blank }) {
  const slide = deck.slides[index];
  return (
    <div className={clsx("flex h-full w-full items-center justify-center", blank === "white" ? "bg-white" : "bg-black")}>
      {!blank && slide && (
        <div style={{ width: `min(100vw, calc(100vh * ${deck.aspect}))` }}>
          <MarpSlide css={deck.css} html={slide.html} dark={dark} label={`Slide ${index + 1} of ${deck.slides.length}`} />
        </div>
      )}
    </div>
  );
}

function HelpBox({ onClose }: { onClose: () => void }) {
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4" onClick={onClose} role="dialog" aria-modal="true" aria-label="Keys in present mode">
      <div className="w-full max-w-md rounded-xl bg-surface p-5 text-sm text-fg shadow-lg" onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center">
          <h2 className="flex-1 text-base font-semibold">Keys in present mode</h2>
          <button type="button" className="rounded p-1 text-muted hover:text-fg" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
          {KEY_HELP.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="font-mono text-xs text-muted">{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-3 text-xs text-muted">Most clickers send PageUp / PageDown, so they work too.</p>
      </div>
    </div>
  );
}

function Overview({ deck, index, dark, onPick, onClose }: { deck: MarpDeck; index: number; dark?: boolean; onPick: (i: number) => void; onClose: () => void }) {
  const current = useRef<HTMLButtonElement>(null);
  useEffect(() => current.current?.focus(), []);
  return (
    <div className="fixed inset-0 z-[55] overflow-auto bg-black/90 p-4 sm:p-8" role="dialog" aria-modal="true" aria-label="All slides">
      <div className="mb-4 flex items-center text-white">
        <h2 className="flex-1 text-sm font-medium">All slides · pick one</h2>
        <button type="button" className="rounded p-1 text-white/70 hover:text-white" onClick={onClose} aria-label="Close the overview">
          <X size={18} />
        </button>
      </div>
      <ol className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
        {deck.slides.map((s, i) => (
          <li key={i}>
            <button
              ref={i === index ? current : undefined}
              type="button"
              onClick={() => onPick(i)}
              className={clsx("block w-full overflow-hidden rounded-md ring-2 focus:outline-none focus-visible:ring-accent", i === index ? "ring-accent" : "ring-transparent hover:ring-white/40")}
              aria-label={`Go to slide ${i + 1}`}
            >
              <MarpSlide css={deck.css} html={s.html} dark={dark} />
            </button>
            <span className="mt-1 block text-xs text-white/70 tabular-nums">{i + 1}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

export type PresentProps = {
  deck: MarpDeck;
  start?: number;
  onExit: () => void;
  /** BroadcastChannel name: the same for the audience and presenter windows of one deck */
  channel?: string;
  /** open the presenter view (a second window); null = not possible here */
  presenterUrl?: string | null;
  /** keep the slide number in the URL hash */
  hash?: boolean;
  dark?: boolean;
  /** planned minutes (front matter `duration`) */
  duration?: number | null;
  title?: string;
};

function startIndex(deck: MarpDeck, start: number | undefined, hash: boolean | undefined): number {
  if (hash) {
    const n = Number(window.location.hash.replace(/^#/, ""));
    if (n >= 1) return Math.min(deck.slides.length - 1, n - 1);
  }
  return Math.min(Math.max(0, start ?? 0), Math.max(0, deck.slides.length - 1));
}

/** The audience view: full screen slides. */
export function AudienceView({ deck, start, onExit, channel, presenterUrl, hash, dark, title }: PresentProps) {
  const [index, setIndexRaw] = useState(() => startIndex(deck, start, hash));
  const [blank, setBlankRaw] = useState<Blank>(null);
  const [overview, setOverview] = useState(false);
  const [help, setHelp] = useState(false);
  const [idle, setIdle] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const fromMsg = useRef(false);
  const count = deck.slides.length;

  const post = useDeckChannel(channel, (m) => {
    if (m.type === "go") {
      fromMsg.current = true;
      setIndexRaw(Math.min(count - 1, Math.max(0, m.index)));
    } else if (m.type === "blank") {
      fromMsg.current = true;
      setBlankRaw(m.value);
    } else if (m.type === "hello") post({ type: "state", index, blank });
  });
  const setIndex = useCallback((fn: (i: number) => number) => {
    setBlankRaw(null);
    setIndexRaw((i) => fn(i));
  }, []);
  const setBlank = (v: Blank) => setBlankRaw((b) => (b === v ? null : v));

  useEffect(() => {
    if (fromMsg.current) {
      fromMsg.current = false;
      return;
    }
    post({ type: "state", index, blank });
  }, [index, blank, post]);

  useEffect(() => {
    if (!hash) return;
    const want = `#${index + 1}`;
    if (window.location.hash !== want) window.history.replaceState(window.history.state, "", want);
  }, [index, hash]);

  // follow the URL: an edited hash, back / forward or a link to "#5" moves to that slide
  useEffect(() => {
    if (!hash) return;
    const onHash = () => {
      const n = Number(window.location.hash.replace(/^#/, ""));
      if (n >= 1) setIndex(() => Math.min(count - 1, n - 1));
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [hash, count, setIndex]);

  useEffect(() => {
    if (title) document.title = `${title} · ${index + 1}/${count}`;
  }, [title, index, count]);

  const fullscreen = useCallback(() => {
    try {
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
      else void box.current?.requestFullscreen?.().catch(() => undefined);
    } catch {
      /* full screen is optional */
    }
  }, []);
  const openPresenter = useCallback(() => {
    if (!presenterUrl) return;
    window.open(presenterUrl, `cairn-presenter-${channel ?? ""}`, "popup,width=1200,height=800");
  }, [presenterUrl, channel]);

  const extra = useCallback(
    (k: string) => {
      if (k === "f" || k === "F") fullscreen();
      else if ((k === "p" || k === "P") && presenterUrl) openPresenter();
      else if (k === "o" || k === "O") setOverview((v) => !v);
      else if (k === "b" || k === "B" || k === ".") setBlank("black");
      else if (k === "w" || k === "W") setBlank("white");
      else if (k === "?") setHelp((v) => !v);
      else return false;
      return true;
    },
    [fullscreen, openPresenter, presenterUrl],
  );
  const exit = useCallback(() => {
    if (help) setHelp(false);
    else if (overview) setOverview(false);
    else onExit();
  }, [help, overview, onExit]);
  useKeys({ count, setIndex, onExit: exit, extra });
  useWakeLock(true);

  // hide the cursor and the controls after 2 s without a mouse move
  useEffect(() => {
    let t = window.setTimeout(() => setIdle(true), 2000);
    const move = () => {
      setIdle(false);
      window.clearTimeout(t);
      t = window.setTimeout(() => setIdle(true), 2000);
    };
    window.addEventListener("mousemove", move);
    return () => {
      window.clearTimeout(t);
      window.removeEventListener("mousemove", move);
    };
  }, []);

  // try full screen at start, only right after the click that opened present mode (a direct
  // page load has no user gesture, and the browser would log a warning); F works any time
  useEffect(() => {
    try {
      const active = (navigator as Navigator & { userActivation?: { isActive: boolean } }).userActivation?.isActive;
      if (active) void box.current?.requestFullscreen?.().catch(() => undefined);
    } catch {
      /* ignore */
    }
    return () => {
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
    };
  }, []);

  const click = (e: React.MouseEvent) => {
    if ((e.target as HTMLElement).closest("button, a")) return;
    const x = e.clientX / window.innerWidth;
    setIndex((i) => (x < 0.25 ? Math.max(0, i - 1) : Math.min(count - 1, i + 1)));
  };

  return (
    <div ref={box} className={clsx("fixed inset-0 z-50 bg-black", idle && "cursor-none")} role="region" aria-label="Present mode" aria-roledescription="slide show" onClick={click}>
      <Stage deck={deck} index={index} dark={dark} blank={blank} />
      <div className="sr-only" aria-live="polite">
        Slide {index + 1} of {count}
      </div>
      <div
        className={clsx(
          "absolute right-3 bottom-3 flex items-center gap-1 rounded-lg bg-black/70 px-2 py-1 text-xs text-white/90 transition-opacity motion-reduce:transition-none",
          idle ? "pointer-events-none opacity-0" : "opacity-100",
        )}
      >
        <CtlButton label="Previous slide" onClick={() => setIndex((i) => Math.max(0, i - 1))}>
          <ChevronLeft size={16} />
        </CtlButton>
        <span className="px-1 tabular-nums">
          {index + 1} / {count}
        </span>
        <CtlButton label="Next slide" onClick={() => setIndex((i) => Math.min(count - 1, i + 1))}>
          <ChevronRight size={16} />
        </CtlButton>
        <CtlButton label="Overview (O)" onClick={() => setOverview(true)}>
          <Grid3x3 size={15} />
        </CtlButton>
        {presenterUrl && (
          <CtlButton label="Presenter view (P)" onClick={openPresenter}>
            <MonitorPlay size={15} />
          </CtlButton>
        )}
        <CtlButton label="Full screen (F)" onClick={fullscreen}>
          <Maximize size={15} />
        </CtlButton>
        <CtlButton label="Keys (?)" onClick={() => setHelp(true)}>
          <HelpCircle size={15} />
        </CtlButton>
        <CtlButton label="Stop (Esc)" onClick={onExit}>
          <X size={16} />
        </CtlButton>
      </div>
      {overview && (
        <Overview
          deck={deck}
          index={index}
          dark={dark}
          onClose={() => setOverview(false)}
          onPick={(i) => {
            setOverview(false);
            setIndex(() => i);
          }}
        />
      )}
      {help && <HelpBox onClose={() => setHelp(false)} />}
    </div>
  );
}

function CtlButton({ label, onClick, children }: { label: string; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      className="rounded p-1.5 text-white/80 hover:bg-white/15 hover:text-white focus-visible:outline-2 focus-visible:outline-white"
    >
      {children}
    </button>
  );
}

const FONT_KEY = "cairn.presenter.font";

/** The presenter view: current and next slide, notes, timer and clock. */
export function PresenterView({ deck, start, onExit, channel, dark, duration, title, audienceUrl }: PresentProps & { audienceUrl?: string }) {
  const [index, setIndexRaw] = useState(() => startIndex(deck, start, false));
  const [blank, setBlankRaw] = useState<Blank>(null);
  const [help, setHelp] = useState(false);
  const [font, setFont] = useState(() => {
    try {
      return Number(localStorage.getItem(FONT_KEY)) || 20;
    } catch {
      return 20;
    }
  });
  const [t0, setT0] = useState(() => Date.now());
  const [paused, setPaused] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const [linked, setLinked] = useState(false);
  const fromMsg = useRef(false);
  const count = deck.slides.length;

  const post = useDeckChannel(channel, (m) => {
    if (m.type === "state") {
      setLinked(true);
      fromMsg.current = true;
      setIndexRaw(Math.min(count - 1, Math.max(0, m.index)));
      setBlankRaw(m.blank);
    } else if (m.type === "go") {
      fromMsg.current = true;
      setIndexRaw(Math.min(count - 1, Math.max(0, m.index)));
    }
  });
  useEffect(() => post({ type: "hello" }), [post]);
  useEffect(() => {
    if (fromMsg.current) {
      fromMsg.current = false;
      return;
    }
    post({ type: "go", index });
  }, [index, post]);
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, []);
  useEffect(() => {
    try {
      localStorage.setItem(FONT_KEY, String(font));
    } catch {
      /* ignore */
    }
  }, [font]);
  useEffect(() => {
    if (title) document.title = `Presenter · ${title}`;
  }, [title]);

  const setIndex = useCallback((fn: (i: number) => number) => setIndexRaw((i) => fn(i)), []);
  const sendBlank = useCallback(
    (v: Blank) => {
      const next = blank === v ? null : v;
      setBlankRaw(next);
      post({ type: "blank", value: next });
    },
    [blank, post],
  );
  const resetTimer = () => {
    setT0(Date.now());
    setPaused(null);
  };
  const togglePause = () => {
    if (paused === null) {
      setPaused(Date.now());
      return;
    }
    const p = paused;
    setT0((x) => x + (Date.now() - p));
    setPaused(null);
  };
  const extra = useCallback(
    (k: string) => {
      if (k === "b" || k === "B" || k === ".") sendBlank("black");
      else if (k === "w" || k === "W") sendBlank("white");
      else if (k === "t" || k === "T") resetTimer();
      else if (k === "?") setHelp((v) => !v);
      else return false;
      return true;
    },
    [sendBlank],
  );
  useKeys({ count, setIndex, onExit: () => (help ? setHelp(false) : onExit()), extra });
  useWakeLock(true);

  const elapsed = (paused ?? now) - t0;
  const planned = duration ? duration * 60_000 : null;
  const over = planned !== null && elapsed > planned;
  const cur = deck.slides[index];
  const next = deck.slides[index + 1];

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-[#141413] text-[#ecebe8]" role="region" aria-label="Presenter view">
      <div className="flex flex-wrap items-center gap-3 border-b border-white/10 px-4 py-2 text-sm">
        <span className="font-medium">{title ?? "Presenter view"}</span>
        <span className="tabular-nums text-white/70">
          Slide {index + 1} / {count}
        </span>
        {blank && <span className="rounded bg-white/15 px-2 py-0.5 text-xs">{blank === "black" ? "Black screen" : "White screen"}</span>}
        {!linked && audienceUrl && (
          <a href={audienceUrl} target="cairn-audience" className="rounded bg-[#0f766e] px-2 py-1 text-xs text-white hover:bg-[#115e59]">
            Open the audience window
          </a>
        )}
        <span className="ml-auto flex items-center gap-3">
          <span className={clsx("font-mono text-lg tabular-nums", over ? "text-[#f87171]" : "text-white")} title="Time used">
            {fmtTime(elapsed)}
            {planned !== null && <span className="text-sm text-white/60"> / {fmtTime(planned)}</span>}
          </span>
          <button type="button" className="rounded p-1 text-white/70 hover:text-white" onClick={togglePause} aria-label={paused === null ? "Pause the timer" : "Go on with the timer"} title={paused === null ? "Pause the timer" : "Go on"}>
            {paused === null ? <Pause size={16} /> : <Play size={16} />}
          </button>
          <button type="button" className="rounded p-1 text-white/70 hover:text-white" onClick={resetTimer} aria-label="Reset the timer (T)" title="Reset the timer (T)">
            <RotateCcw size={16} />
          </button>
          <span className="font-mono text-white/60 tabular-nums" title="Clock">
            {new Date(now).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
          </span>
          <button type="button" className="rounded p-1 text-white/70 hover:text-white" onClick={() => setHelp(true)} aria-label="Keys (?)">
            <HelpCircle size={16} />
          </button>
          <button type="button" className="rounded p-1 text-white/70 hover:text-white" onClick={onExit} aria-label="Close the presenter view">
            <X size={16} />
          </button>
        </span>
      </div>
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 p-4 lg:grid-cols-[3fr_2fr]">
        <div className="flex min-h-0 flex-col gap-2">
          <div className="text-xs tracking-wide text-white/50 uppercase">Now</div>
          <div className="relative">
            {cur && <MarpSlide css={deck.css} html={cur.html} dark={dark} label={`Current slide ${index + 1}`} />}
            {blank && <div className={clsx("absolute inset-0 grid place-items-center text-sm", blank === "white" ? "bg-white/80 text-black" : "bg-black/80 text-white")}>The audience sees a {blank} screen</div>}
          </div>
          <div className="mt-2 flex items-center gap-2">
            <button type="button" className="inline-flex items-center gap-1 rounded-md bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20 disabled:opacity-40" onClick={() => setIndex((i) => Math.max(0, i - 1))} disabled={index === 0}>
              <ChevronLeft size={15} /> Back
            </button>
            <button type="button" className="inline-flex items-center gap-1 rounded-md bg-[#0f766e] px-3 py-1.5 text-sm text-white hover:bg-[#115e59] disabled:opacity-40" onClick={() => setIndex((i) => Math.min(count - 1, i + 1))} disabled={index >= count - 1}>
              Next <ChevronRight size={15} />
            </button>
            <button type="button" className="ml-2 inline-flex items-center gap-1 rounded-md bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20" onClick={() => sendBlank("black")} aria-pressed={blank === "black"}>
              <Square size={13} /> Black (B)
            </button>
          </div>
        </div>
        <div className="flex min-h-0 flex-col gap-3">
          <div>
            <div className="mb-1 text-xs tracking-wide text-white/50 uppercase">Next</div>
            {next ? <MarpSlide css={deck.css} html={next.html} dark={dark} label={`Next slide ${index + 2}`} className="opacity-90" /> : <p className="rounded-md border border-white/10 p-6 text-center text-sm text-white/60">This is the last slide.</p>}
          </div>
          <div className="flex min-h-0 flex-1 flex-col">
            <div className="mb-1 flex items-center gap-2 text-xs tracking-wide text-white/50 uppercase">
              <span className="flex-1">Notes</span>
              <button type="button" className="rounded px-1.5 py-0.5 text-white/70 hover:bg-white/10" onClick={() => setFont((f) => Math.max(12, f - 2))} aria-label="Smaller notes">
                A−
              </button>
              <button type="button" className="rounded px-1.5 py-0.5 text-white/70 hover:bg-white/10" onClick={() => setFont((f) => Math.min(40, f + 2))} aria-label="Bigger notes">
                A+
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-auto rounded-md bg-white/5 p-3 leading-snug whitespace-pre-wrap" style={{ fontSize: font }}>
              {cur?.notes || <span className="text-white/40">No notes on this slide. Write notes as {"<!-- ... -->"} in the slide.</span>}
            </div>
          </div>
        </div>
      </div>
      {help && <HelpBox onClose={() => setHelp(false)} />}
    </div>
  );
}
