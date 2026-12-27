import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  api, ApiError, Cart, GenieEvent, Line, liveStatus, PlacedOrder, Preview, Profile, sendMessage, tokenStore, Trace,
  TrackInfo, Usual, VegType,
} from "./api";
import { canListen, canSpeak, listenOnce, speak, stopSpeaking } from "./voice";

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const DIETS = [
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-vegetarian" },
];
/** Suggestions by time of day (bonus), from the browser's local clock. */
function examplesFor(hour: number): string[] {
  const always = "Something spicy under 300 that arrives in 30 minutes";
  if (hour >= 6 && hour < 11) return ["A South Indian breakfast under 200", "Masala dosa, quick", always];
  if (hour >= 11 && hour < 16) return ["A filling lunch under 350", "Biryani for two", always];
  if (hour >= 16 && hour < 19) return ["A street-food snack under 150", "Something sweet for the evening", always];
  if (hour >= 19 && hour < 23) return ["Dinner for two under 600", "Something light and healthy", always];
  return ["A late-night snack that arrives in 30 minutes", "A dessert under 150", always];
}

const LIVE_TEXT: Record<string, string> = {
  ACCEPTED: "The restaurant accepted your order.",
  PREPARING: "Your food is being prepared.",
  OUT_FOR_DELIVERY: "Your order is out for delivery.",
  DELIVERED: "Delivered. Enjoy your meal!",
  CANCELLED: "Your order was cancelled.",
};
const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];

const ERROR_TEXT: Record<string, string> = {
  SESSION_CONFLICT: "This chat changed in another tab. Reload to continue.",
  SESSION_BUSY: "Genie is still working on your previous message. Try again in a moment.",
  AGENT_TIMEOUT: "That took too long and nothing was ordered. Please try again.",
  RATE_LIMITED: "Too many requests. Wait a few seconds and try again.",
};

type MsgBody =
  | { role: "user" | "genie"; text: string }
  | { role: "preview"; preview: Preview }
  | { role: "order"; order: PlacedOrder };
type Msg = MsgBody & { id: number };

/** The Indian food-label mark: green square and dot for veg, brown triangle for non-veg, yellow dot for egg. */
function DietMark({ type, jain }: { type?: VegType; jain?: boolean }) {
  if (!type) return null;
  const label = type === "veg" ? (jain ? "Vegetarian, Jain-friendly" : "Vegetarian") : type === "egg" ? "Contains egg" : "Non-vegetarian";
  return (
    <span className={`mark mark-${type}`} role="img" aria-label={label} title={label}>
      {type === "nonveg" ? <span className="tri" /> : <span className="dot" />}
    </span>
  );
}

function Lines({ lines, showUnit }: { lines: Line[]; showUnit?: boolean }) {
  return (
    <ul className="lines">
      {lines.map((l) => (
        <li key={l.dish_id}>
          <DietMark type={l.veg_type} jain={l.jain_friendly} />
          <span className="qty">{l.quantity}×</span>
          <span className="dish">{l.name}{showUnit && <small className="unit"> @ ₹{l.unit_price_inr}</small>}</span>
          <span className="amt">₹{l.line_total_inr}</span>
        </li>
      ))}
    </ul>
  );
}

type Mode = "quick" | "signup" | "login";

function Setup({ onReady }: { onReady: () => void }) {
  const [mode, setMode] = useState<Mode>("quick");
  const [diet, setDiet] = useState("veg");
  const [city, setCity] = useState("Bengaluru");
  const [allergens, setAllergens] = useState("");
  const [budget, setBudget] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [address, setAddress] = useState("");
  const [lat, setLat] = useState("");
  const [lng, setLng] = useState("");
  const [pasted, setPasted] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function create(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (mode === "signup" && (lat === "") !== (lng === "")) {
      setError("Enter both latitude and longitude, or leave both empty to use an approximate city-centre point.");
      return;
    }
    setBusy(true);
    try {
      const list = allergens.split(",").map((a) => a.trim()).filter(Boolean);
      const profile = { diet, city, allergens: list, ...(budget ? { budget: Number(budget) } : {}) };
      let token: string;
      if (mode === "login") token = (await api.login(email, password)).token;
      else if (mode === "signup") {
        token = (await api.signup({
          ...profile, email, password,
          ...(address.trim() ? { address_line: address.trim() } : {}),
          ...(lat !== "" && lng !== "" ? { delivery_lat: Number(lat), delivery_lng: Number(lng) } : {}),
        })).token;
      } else token = (await api.evalToken(profile)).token;
      tokenStore.set(token);
      onReady();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not reach the server. Check that it is running.");
    } finally {
      setBusy(false);
    }
  }

  function usePasted(e: FormEvent) {
    e.preventDefault();
    if (!pasted.trim()) return;
    tokenStore.set(pasted.trim());
    onReady();
  }

  return (
    <main className="setup">
      <h1 className="wordmark">Twiggy Genie</h1>
      <p className="lede">
        Tell Genie what you feel like eating. It checks every dish against your diet, allergies and limits, and
        orders only after you approve the exact order.
      </p>
      <div className="segmented tabs" role="tablist" aria-label="How to start">
        {([["quick", "Quick start"], ["signup", "Create account"], ["login", "Log in"]] as [Mode, string][]).map(([m, label]) => (
          <button key={m} type="button" role="tab" aria-selected={mode === m} className={mode === m ? "on" : ""}
            onClick={() => { setMode(m); setError(null); }}>{label}</button>
        ))}
      </div>
      <form onSubmit={create} className="setup-form">
        {mode !== "quick" && (
          <>
            <label className="field">
              <span>Email</span>
              <input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
            </label>
            <label className="field">
              <span>Password</span>
              <input type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} required
                minLength={mode === "signup" ? 8 : undefined} value={password} onChange={(e) => setPassword(e.target.value)} />
            </label>
          </>
        )}
        {mode !== "login" && <>
        <fieldset>
          <legend>Your diet</legend>
          <div className="segmented">
            {DIETS.map((d) => (
              <label key={d.value} className={diet === d.value ? "on" : ""}>
                <input type="radio" name="diet" value={d.value} checked={diet === d.value} onChange={() => setDiet(d.value)} />
                {d.label}
              </label>
            ))}
          </div>
        </fieldset>
        <label className="field">
          <span>City</span>
          <select value={city} onChange={(e) => setCity(e.target.value)}>
            {CITIES.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label className="field">
          <span>Allergies</span>
          <input value={allergens} onChange={(e) => setAllergens(e.target.value)} placeholder="peanut, milk" />
          <small>Separate with commas. Anything the menu data can't check blocks ordering, to keep you safe.</small>
        </label>
        <label className="field">
          <span>Budget per order (optional)</span>
          <input inputMode="numeric" pattern="[0-9]*" value={budget} onChange={(e) => setBudget(e.target.value.replace(/\D/g, ""))} placeholder="₹" />
          <small>A hard limit: Genie never previews an order above it.</small>
        </label>
        </>}
        {mode === "signup" && (
          <fieldset>
            <legend>Delivery address</legend>
            <label className="field">
              <span>Address</span>
              <input value={address} maxLength={200} onChange={(e) => setAddress(e.target.value)} placeholder="Flat, street, area" />
            </label>
            <div className="row">
              <label className="field"><span>Latitude</span>
                <input inputMode="decimal" value={lat} onChange={(e) => setLat(e.target.value.replace(/[^0-9.-]/g, ""))} /></label>
              <label className="field"><span>Longitude</span>
                <input inputMode="decimal" value={lng} onChange={(e) => setLng(e.target.value.replace(/[^0-9.-]/g, ""))} /></label>
            </div>
            <small>Without coordinates, delivery times are estimated from the city centre and marked approximate.</small>
          </fieldset>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="primary" disabled={busy}>
          {busy ? "Please wait…" : mode === "login" ? "Log in" : mode === "signup" ? "Create account" : "Start ordering"}
        </button>
      </form>
      <details className="have-token">
        <summary>I already have a token</summary>
        <form onSubmit={usePasted}>
          <input value={pasted} onChange={(e) => setPasted(e.target.value)} placeholder="tg_…" aria-label="Token" />
          <button>Use token</button>
        </form>
      </details>
    </main>
  );
}

/** An order with live tracking (G3): the server pushes each status change, which is also posted into the chat. */
function OrderCard({ order, onUpdate }: { order: PlacedOrder; onUpdate: (text: string) => void }) {
  const [info, setInfo] = useState<TrackInfo | null>(null);
  const [live, setLive] = useState("PLACED");
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const update = useRef(onUpdate);
  update.current = onUpdate;

  useEffect(() => {
    const abort = new AbortController();
    let last = "";
    (async () => {
      for (let attempt = 0; attempt < 5 && !abort.signal.aborted; attempt++) {
        try {
          for await (const e of liveStatus(order.order_id, abort.signal)) {
            setConnected(true);
            if (e.type === "status" && e.status !== last) {
              if (last && LIVE_TEXT[e.status]) update.current(LIVE_TEXT[e.status]);
              last = e.status;
              setLive(e.status);
            }
            if (e.type === "end") return;
          }
          return;
        } catch {
          if (abort.signal.aborted) return;
          setConnected(false);
          await new Promise((r) => setTimeout(r, 3000 * (attempt + 1)));  // reconnect after a dropped connection
        }
      }
    })();
    return () => abort.abort();
  }, [order.order_id]);

  const run = async (fn: () => Promise<TrackInfo>) => {
    setError(null);
    try {
      const t = await fn();
      setInfo(t);
      setLive(t.status);
    } catch (e) { setError(e instanceof ApiError ? e.message : "The request failed."); }
  };
  const cancelled = live === "CANCELLED";
  const step = STEPS.indexOf(live);
  return (
    <div className="order-card">
      <p className="order-title">{cancelled ? "Order cancelled" : live === "DELIVERED" ? "Delivered" : "Order placed"}</p>
      <p>Total ₹{order.total_inr}, about {order.eta_minutes} min.</p>
      {!cancelled && (
        <ol className="progress" aria-label="Order progress">
          {STEPS.map((s, i) => (
            <li key={s} className={i <= step ? "done" : ""} aria-current={i === step ? "step" : undefined}>
              {s.replace(/_/g, " ").toLowerCase()}
            </li>
          ))}
        </ol>
      )}
      <p className="status">
        {connected ? "Live updates on" : "Connecting to live updates…"}
        {info && !cancelled && <>, expected by {new Date(info.expected_delivery_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</>}
      </p>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="row">
        <button onClick={() => run(() => api.track(order.order_id))}>Check status</button>
        {(live === "PLACED" || live === "ACCEPTED") && (
          <button className="quiet" onClick={() => run(() => api.cancel(order.order_id))}>Cancel order</button>
        )}
      </div>
    </div>
  );
}

function Ticket({ p, live, busy, onAnswer }: { p: Preview; live: boolean; busy: boolean; onAnswer: (t: string) => void }) {
  return (
    <section className={`ticket${live ? " live" : ""}`} aria-label={`Order preview from ${p.restaurant.name}`}>
      <header>
        <p className="ticket-from">{p.restaurant.name}</p>
        {p.eta_minutes != null && <p className="ticket-eta">about {p.eta_minutes} min</p>}
      </header>
      <Lines lines={p.lines} showUnit />
      <p className="ticket-sub"><span>Subtotal</span><span>₹{p.total_inr}</span></p>
      <p className="ticket-sub"><span>Fees</span><span>₹0</span></p>
      <p className="ticket-total"><span>Total payable</span><span>₹{p.total_inr}</span></p>
      <p className="ticket-addr">
        Deliver to {p.delivery.address_line}
        {p.delivery.approximate && <span className="approx"> · approximate location (city centre), ETA is an estimate</span>}
      </p>
      {p.warnings.map((w) => <p key={w} className="ticket-note">{w}</p>)}
      {p.requires_reconfirmation && <p className="ticket-note strong">Above ₹2000, so you'll confirm twice.</p>}
      {live && (
        <div className="approve">
          <button className="primary" disabled={busy} onClick={() => onAnswer("yes")}>Place this order</button>
          <button className="quiet" disabled={busy} onClick={() => onAnswer("no")}>Don't order</button>
        </div>
      )}
    </section>
  );
}

function Chat({ onSignOut }: { onSignOut: () => void }) {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [session, setSession] = useState<{ id: string; version: number } | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [draft, setDraft] = useState("");
  const [streaming, setStreaming] = useState("");
  const [state, setState] = useState("IDLE");
  const [busy, setBusy] = useState(false);
  const [cart, setCart] = useState<Cart | null>(null);
  const [traces, setTraces] = useState<Trace[]>([]);
  const [usage, setUsage] = useState<Extract<GenieEvent, { type: "usage" }> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [usual, setUsual] = useState<Usual | null>(null);
  const [voiceOut, setVoiceOut] = useState(false);
  const [listening, setListening] = useState(false);
  const voiceOutRef = useRef(false);
  voiceOutRef.current = voiceOut;
  const nextId = useRef(1);
  const examples = examplesFor(new Date().getHours());
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const push = (m: MsgBody) => {
    const id = nextId.current++;
    setMsgs((xs) => [...xs, { ...m, id }]);
    if (m.role === "genie" && voiceOutRef.current) speak(m.text);
  };

  useEffect(() => {
    (async () => {
      try {
        setProfile(await api.profile());
        setCart(await api.cart());
        api.usual().then((u) => setUsual(u.usual)).catch(() => setUsual(null));  // optional (G2); never blocks the chat
        const s = await api.newSession();
        setSession({ id: s.session_id, version: s.version });
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) onSignOut();
        else setError("Could not reach the server.");
      }
    })();
  }, [onSignOut]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [msgs, streaming]);

  const send = useCallback(async (text: string) => {
    if (!session || busy || !text.trim()) return;
    setBusy(true);
    setError(null);
    push({ role: "user", text });
    setDraft("");
    let version = session.version;
    try {
      for await (const e of sendMessage(session.id, text, version)) {
        if (e.type === "message_delta") setStreaming((s) => s + e.text);
        else if (e.type === "message") {
          setStreaming("");
          if (e.kind === "text") push({ role: "genie", text: e.text }); // previews and orders render as cards
          else if (voiceOutRef.current) speak(e.text);  // but are still read aloud in voice mode
        }
        else if (e.type === "trace") setTraces((t) => [{ tool: e.tool, ok: e.ok, error_code: e.error_code, latency_ms: e.latency_ms }, ...t].slice(0, 40));
        else if (e.type === "usage") setUsage(e);
        else if (e.type === "preview") push({ role: "preview", preview: e.preview });
        else if (e.type === "order") push({ role: "order", order: e.order });
        else if (e.type === "done") { version = e.session_version; setState(e.state); }
        else if (e.type === "error") setError(ERROR_TEXT[e.code] ?? e.message);
      }
      setCart(await api.cart());
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The connection dropped. Send your message again.");
    } finally {
      setStreaming("");
      setSession((s) => (s ? { ...s, version } : s));
      setBusy(false);
      inputRef.current?.focus();
    }
  }, [session, busy]);

  const lastPreviewId = [...msgs].reverse().find((m) => m.role === "preview")?.id;
  const awaiting = state === "PREVIEWED" || state === "AWAITING_RECONFIRM";

  return (
    <div className="app">
      <header className="topbar">
        <p className="wordmark small">Twiggy Genie</p>
        {profile && (
          <ul className="chips" aria-label="Your profile">
            <li>{profile.city}</li>
            <li>{DIETS.find((d) => d.value === profile.diet)?.label ?? profile.diet}</li>
            {profile.allergens.map((a) => <li key={a} className="chip-allergen">No {a.replace("_", " ")}</li>)}
            {profile.untracked_allergens.map((a) => <li key={a} className="chip-block">Can't check {a}</li>)}
            {profile.budget_inr != null && <li>Budget ₹{profile.budget_inr}</li>}
            <li className={profile.delivery_point_source === "city_centroid" ? "chip-approx" : ""}
              title={profile.delivery_point_source === "city_centroid" ? "Approximate location: ETAs are estimated from the city centre" : "Pinned delivery location"}>
              {profile.delivery_point_source === "city_centroid" ? "Approximate location" : profile.address_line}
            </li>
          </ul>
        )}
        <button className="quiet" onClick={onSignOut}>Change profile</button>
      </header>

      <main className="chat" aria-live="polite">
        {msgs.length === 0 && (
          <div className="empty">
            <p>What are you in the mood for?</p>
            <div className="examples">
              {usual && (
                <button className="usual" onClick={() => send("my usual")} disabled={!session}
                  title={usual.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")}>
                  Your usual from {usual.restaurant_name}?
                </button>
              )}
              {examples.map((x) => <button key={x} onClick={() => send(x)} disabled={!session}>{x}</button>)}
            </div>
          </div>
        )}
        {msgs.map((m) =>
          m.role === "preview" ? (
            <Ticket key={m.id} p={m.preview} live={m.id === lastPreviewId && awaiting} busy={busy} onAnswer={send} />
          ) : m.role === "order" ? (
            <OrderCard key={m.id} order={m.order} onUpdate={(text) => push({ role: "genie", text })} />
          ) : (
            <p key={m.id} className={`bubble ${m.role}`}>{m.text}</p>
          ),
        )}
        {state === "AWAITING_RECONFIRM" && !busy && (
          <div className="approve reconfirm">
            <button className="primary" onClick={() => send("yes")}>Yes, place it</button>
            <button className="quiet" onClick={() => send("no")}>Stop</button>
          </div>
        )}
        {state === "PROPOSED" && !busy && (
          <div className="approve">
            <button onClick={() => send("yes")}>Yes</button>
            <button className="quiet" onClick={() => send("no")}>No</button>
          </div>
        )}
        {streaming && <p className="bubble genie typing">{streaming}</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <div ref={endRef} />
      </main>

      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(draft); }}>
        <label htmlFor="msg" className="sr-only">Message Genie</label>
        <textarea
          id="msg" ref={inputRef} rows={1} value={draft} maxLength={1000}
          placeholder={awaiting ? "Say yes to order, or tell Genie what to change" : "Ask for a dish, a cuisine or a budget"}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(draft); } }}
        />
        {canListen() && (
          <button type="button" className={listening ? "mic on" : "mic"} disabled={busy || !session || listening}
            aria-label="Speak your order" title="Speak your order (English or Hinglish)"
            onClick={() => {
              setError(null);
              setListening(true);
              listenOnce((text) => { setListening(false); send(text); },
                         (message) => { setListening(false); setError(message); });
            }}>
            {listening ? "Listening…" : "🎤"}
          </button>
        )}
        {canSpeak() && (
          <button type="button" className={voiceOut ? "speaker on" : "speaker"} aria-pressed={voiceOut}
            aria-label="Read Genie's replies aloud" title="Read Genie's replies aloud"
            onClick={() => { if (voiceOut) stopSpeaking(); setVoiceOut(!voiceOut); }}>
            {voiceOut ? "🔊" : "🔈"}
          </button>
        )}
        <button className="primary" disabled={busy || !draft.trim() || !session}>Send</button>
      </form>

      <aside className="side">
        <section aria-labelledby="cart-h">
          <h2 id="cart-h">Cart</h2>
          {cart && cart.lines.length > 0 ? (
            <>
              <p className="from">{cart.restaurant?.name}</p>
              <Lines lines={cart.lines} />
              <p className="cart-total"><span>Total</span><span>₹{cart.total_inr}</span></p>
            </>
          ) : <p className="muted">Empty. Dishes Genie adds show up here.</p>}
        </section>
        <section aria-labelledby="trace-h">
          <h2 id="trace-h">What Genie did</h2>
          {usage && (
            <p className={usage.fallback_reason ? "model-line approx" : "model-line muted"}>
              {usage.fallback_reason
                ? `Understood by the built-in parser (${usage.fallback_from?.split(":")[0] ?? "model"} ${usage.fallback_reason.replace(/_/g, " ")}). Safety rules are unchanged.`
                : `Understood by ${usage.provider} · ${usage.model} · ${Math.round(usage.latency_ms)} ms · ${usage.input_tokens}+${usage.output_tokens} tokens`}
            </p>
          )}
          {traces.length === 0 ? <p className="muted">Each server step appears here, newest first.</p> : (
            <ol className="trace" reversed>
              {traces.map((t, i) => (
                <li key={traces.length - i} className={t.ok ? "" : "fail"}>
                  <code>{t.tool}</code>
                  <span>{t.ok ? "ok" : t.error_code?.replace(/_/g, " ").toLowerCase()}</span>
                  <span className="ms">{Math.round(t.latency_ms)} ms</span>
                </li>
              ))}
            </ol>
          )}
        </section>
      </aside>
    </div>
  );
}

export default function App() {
  const [ready, setReady] = useState(() => Boolean(tokenStore.get()));
  const signOut = useCallback(() => { tokenStore.clear(); setReady(false); }, []);
  return ready ? <Chat onSignOut={signOut} /> : <Setup onReady={() => setReady(true)} />;
}
