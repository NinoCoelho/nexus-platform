/** Botão de microfone: grava com MediaRecorder, transcreve no engine (POST /api/transcribe). */
import { useEffect, useRef, useState } from "react";
import { Loader2, Mic, X } from "lucide-react";
import { appFetch } from "../../apps/http";
import { toast } from "../../ui";
import { useT } from "../../../i18n";
import "./voice.css";

const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];

function fmt(s: number): string {
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

async function errorDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") return body.detail;
  } catch { /* sem corpo JSON */ }
  return `HTTP ${res.status}`;
}

export function MicButton({ onText, disabled }: { onText: (t: string) => void; disabled?: boolean }) {
  const { t } = useT();
  const [state, setState] = useState<"idle" | "recording" | "sending">("idle");
  const [seconds, setSeconds] = useState(0);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const cancelledRef = useRef(false);
  const onTextRef = useRef(onText);
  onTextRef.current = onText;

  function releaseStream() {
    streamRef.current?.getTracks().forEach((t) => t.stop());
    streamRef.current = null;
  }

  useEffect(() => {
    if (state !== "recording") return;
    setSeconds(0);
    const id = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => window.clearInterval(id);
  }, [state]);

  // desmontou gravando: descarta sem transcrever
  useEffect(() => () => {
    cancelledRef.current = true;
    if (recorderRef.current?.state === "recording") recorderRef.current.stop();
    releaseStream();
  }, []);

  async function transcribe(blob: Blob, mime: string) {
    setState("sending");
    try {
      const ext = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
      const form = new FormData();
      form.append("file", blob, `audio.${ext}`);
      const res = await appFetch("/api/transcribe", { method: "POST", body: form });
      if (!res.ok) throw new Error(await errorDetail(res));
      const { text } = (await res.json()) as { text?: string };
      const heard = (text ?? "").trim();
      if (heard) onTextRef.current(heard);
      else toast(t("chat.mic.noSpeech"), "error");
    } catch (e) {
      toast(t("chat.mic.failed", { reason: e instanceof Error ? e.message : String(e) }), "error");
    } finally {
      setState("idle");
    }
  }

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      toast(t("chat.mic.unsupported"), "error");
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      const name = (e as DOMException)?.name;
      toast(
        name === "NotAllowedError" || name === "SecurityError"
          ? t("chat.mic.denied")
          : name === "NotFoundError"
            ? t("chat.mic.notFound")
            : t("chat.mic.error"),
        "error",
      );
      return;
    }
    const mime = MIME_CANDIDATES.find((m) => MediaRecorder.isTypeSupported(m));
    const recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    streamRef.current = stream;
    recorderRef.current = recorder;
    chunksRef.current = [];
    cancelledRef.current = false;
    recorder.ondataavailable = (ev) => { if (ev.data.size) chunksRef.current.push(ev.data); };
    recorder.onstop = () => {
      releaseStream();
      const type = recorder.mimeType || mime || "audio/webm";
      const blob = new Blob(chunksRef.current, { type });
      chunksRef.current = [];
      if (cancelledRef.current || !blob.size) { setState("idle"); return; }
      void transcribe(blob, type);
    };
    recorder.start();
    setState("recording");
  }

  function stop(cancel: boolean) {
    cancelledRef.current = cancel;
    if (recorderRef.current?.state === "recording") recorderRef.current.stop();
    else { releaseStream(); setState("idle"); }
  }

  if (state === "recording") {
    return (
      <span className="mic-recording" role="status" aria-label={t("chat.mic.recording")}>
        <button type="button" className="mic-cancel" title={t("chat.mic.cancel")} aria-label={t("chat.mic.cancel")} onClick={() => stop(true)}>
          <X size={14} />
        </button>
        <span className="mic-dot" aria-hidden="true" />
        <span className="mic-time">{fmt(seconds)}</span>
        <button type="button" className="mic-stop" title={t("chat.mic.stopTranscribe")} aria-label={t("chat.mic.stopTranscribe")} onClick={() => stop(false)}>
          <Mic size={16} />
        </button>
      </span>
    );
  }

  return (
    <button
      type="button"
      className="mic-btn"
      title={state === "sending" ? t("chat.mic.transcribing") : t("chat.mic.record")}
      aria-label={state === "sending" ? t("chat.mic.transcribingAria") : t("chat.mic.record")}
      disabled={disabled || state === "sending"}
      onClick={() => void start()}
    >
      {state === "sending" ? <Loader2 size={16} className="mic-spin" /> : <Mic size={16} />}
    </button>
  );
}
