// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Public showcase of the Nexus video series (#/videos). Full screen, no shell,
// works without a session. Catalog: src/content/videos.json (scripts/sync-videos.mjs).
import { useEffect, useState } from "react";
import { Play, X, Clock, ArrowLeft } from "lucide-react";
import { useT } from "../i18n";
import { VIDEO_CATEGORIES, byCategory, sortedByNumber, type Video } from "../content/videos";
import "../styles/videos.css";

const embedUrl = (id: string, autoplay: boolean) =>
  `https://www.youtube-nocookie.com/embed/${encodeURIComponent(id)}?rel=0${autoplay ? "&autoplay=1" : ""}`;

/** mm:ss */
function fmtMmSs(total: number): string {
  const s = Math.max(0, Math.round(total));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export default function Videos() {
  const { t } = useT();
  const [playing, setPlaying] = useState<Video | null>(null);

  useEffect(() => {
    const prev = document.title;
    document.title = `${t("videos.title")} · Nexus`;
    return () => { document.title = prev; };
  }, [t]);

  useEffect(() => {
    if (!playing) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPlaying(null); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [playing]);

  return (
    <div className="vid-page">
      <header className="vid-hero">
        <a className="vid-back" href="#/"><ArrowLeft size={14} /> {t("videos.back")}</a>
        <p className="vid-eyebrow">{t("videos.eyebrow")}</p>
        <h1>{t("videos.hero.title")}</h1>
        <p className="vid-sub">{t("videos.hero.subtitle")}</p>
        <p className="vid-count">{t("videos.hero.count", { n: sortedByNumber.length })}</p>
      </header>

      <main className="vid-main">
        {VIDEO_CATEGORIES.map((cat) => (
          <section key={cat} className="vid-section" aria-label={cat}>
            <h2>{cat}</h2>
            <div className="vid-grid">
              {byCategory(cat).map((v) => (
                <VideoCard key={v.id} video={v} onPlay={setPlaying} />
              ))}
            </div>
          </section>
        ))}
      </main>

      {playing && playing.youtube_id && (
        <div className="vid-modal" role="dialog" aria-modal="true" aria-label={playing.title} onClick={() => setPlaying(null)}>
          <div className="vid-modal-box" onClick={(e) => e.stopPropagation()}>
            <button className="vid-modal-close" onClick={() => setPlaying(null)} aria-label={t("videos.player.close")} autoFocus>
              <X size={18} />
            </button>
            <div className="vid-frame">
              <iframe
                src={embedUrl(playing.youtube_id, true)}
                title={t("videos.player.iframeTitle", { title: playing.title })}
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; fullscreen"
                allowFullScreen
              />
            </div>
            <p className="vid-modal-title">{playing.title}</p>
          </div>
        </div>
      )}
    </div>
  );
}

function VideoCard({ video: v, onPlay }: { video: Video; onPlay: (v: Video) => void }) {
  const { t } = useT();
  const live = !!v.youtube_id;
  return (
    <article className={`vid-card${live ? "" : " is-soon"}`}>
      <div className="vid-media">
        {live ? (
          <>
            <iframe
              src={embedUrl(v.youtube_id!, false)}
              title={t("videos.player.iframeTitle", { title: v.title })}
              loading="lazy"
              tabIndex={-1}
              allow="encrypted-media; picture-in-picture"
            />
            <button className="vid-play" onClick={() => onPlay(v)} aria-label={t("videos.play", { title: v.title })}>
              <span><Play size={22} fill="currentColor" /></span>
            </button>
          </>
        ) : (
          <div className="vid-placeholder" aria-hidden="true">
            <span className="vid-bignum">{v.number === 0 ? "★" : v.number}</span>
          </div>
        )}
        <span className="vid-badge">{v.number === 0 ? t("videos.overview") : t("videos.episode", { n: v.number })}</span>
      </div>
      <div className="vid-body">
        <h3>{v.title}</h3>
        <p>{v.description}</p>
        <div className="vid-meta">
          <span className="vid-dur"><Clock size={12} /> {fmtMmSs(v.duration_seconds)}</span>
          {!live && <span className="vid-soon">{t("videos.soon")}</span>}
        </div>
      </div>
    </article>
  );
}
