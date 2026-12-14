/** Botão de microfone: grava com MediaRecorder, transcreve no engine (POST /api/transcribe). */
import { useEffect, useRef, useState } from "react";
import { Loader2, Mic, X } from "lucide-react";
import { appFetch } from "../../apps/http";
import { toast } from "../../ui";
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
      const t = (text ?? "").trim();
      if (t) onTextRef.current(t);
      else toast("Não consegui entender o áudio.", "error");
    } catch (e) {
      toast(`Falha na transcrição: ${e instanceof Error ? e.message : String(e)}`, "error");
    } finally {
      setState("idle");
    }
  }

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      toast("Este navegador não suporta gravação de áudio.", "error");
      return;
    }
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      const name = (e as DOMException)?.name;
      toast(
        name === "NotAllowedError" || name === "SecurityError"
          ? "Permissão do microfone negada. Libere o acesso nas configurações do navegador."
          : name === "NotFoundError"
            ? "Nenhum microfone encontrado."
            : "Não foi possível acessar o microfone.",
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
      <span className="mic-recording" role="status" aria-label="Gravando áudio">
        <button type="button" className="mic-cancel" title="Cancelar gravação" aria-label="Cancelar gravação" onClick={() => stop(true)}>
          <X size={14} />
        </button>
        <span className="mic-dot" aria-hidden="true" />
        <span className="mic-time">{fmt(seconds)}</span>
        <button type="button" className="mic-stop" title="Parar e transcrever" aria-label="Parar e transcrever" onClick={() => stop(false)}>
          <Mic size={16} />
        </button>
      </span>
    );
  }

  return (
    <button
      type="button"
      className="mic-btn"
      title={state === "sending" ? "Transcrevendo…" : "Gravar áudio"}
      aria-label={state === "sending" ? "Transcrevendo áudio" : "Gravar áudio"}
      disabled={disabled || state === "sending"}
      onClick={() => void start()}
    >
      {state === "sending" ? <Loader2 size={16} className="mic-spin" /> : <Mic size={16} />}
    </button>
  );
}
