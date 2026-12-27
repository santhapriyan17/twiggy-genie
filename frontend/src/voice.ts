// Voice ordering (bonus): speech in through the browser's Web Speech API, speech out through speechSynthesis.
// Everything runs in the browser; audio never reaches our server. A spoken order goes through exactly the same
// chat turn as a typed one, so the preview and the explicit "yes" are still required.

interface RecognitionResultEvent {
  results: ArrayLike<ArrayLike<{ transcript: string }>>;
}

interface Recognition {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((e: RecognitionResultEvent) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
}

type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | undefined {
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition;
}

export const canListen = (): boolean => typeof window !== "undefined" && recognitionCtor() !== undefined;
export const canSpeak = (): boolean => typeof window !== "undefined" && "speechSynthesis" in window;

/** Listens once (Indian English, which also catches most Hinglish) and resolves with the transcript. */
export function listenOnce(onDone: (text: string) => void, onError: (message: string) => void): () => void {
  const Ctor = recognitionCtor();
  if (!Ctor) {
    onError("Voice input is not supported in this browser. Try Chrome or Edge.");
    return () => undefined;
  }
  const r = new Ctor();
  r.lang = "en-IN";
  r.interimResults = false;
  r.maxAlternatives = 1;
  let heard = false;
  r.onresult = (e) => {
    const text = e.results[0]?.[0]?.transcript?.trim() ?? "";
    if (text) {
      heard = true;
      onDone(text);
    }
  };
  r.onerror = (e) => onError(e.error === "not-allowed" ? "Microphone access was blocked." : "I didn't catch that. Try again.");
  r.onend = () => { if (!heard) onError("I didn't catch that. Try again."); };
  r.start();
  return () => r.stop();
}

export function speak(text: string): void {
  if (!canSpeak()) return;
  const u = new SpeechSynthesisUtterance(text.replace(/₹/g, "rupees "));
  u.lang = "en-IN";
  const voice = window.speechSynthesis.getVoices().find((v) => v.lang === "en-IN");
  if (voice) u.voice = voice;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(u);
}

export function stopSpeaking(): void {
  if (canSpeak()) window.speechSynthesis.cancel();
}
