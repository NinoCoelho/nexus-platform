// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

/** Master-only: running and new version codes plus the release notes from
 * `GET /admin/release-notes` (commits grouped by release), with the update
 * button when there is something to apply. */
import { useEffect, useState } from "react";
import { api } from "../../api";
import { errorMessage, fmtDate, useT } from "../../i18n";
import { versionLabel, type PlatformVersionInfo } from "../../hooks/usePlatformVersion";
import { Dialog, Skeleton } from "../ui";

interface Change {
  scope: string;
  text: string;
}

interface Release {
  version: string;
  commit: string | null;
  date: string | null;
  features: Change[];
  fixes: Change[];
  other: Change[];
}

const GROUPS = [
  ["features", "shell.release.features"],
  ["fixes", "shell.release.fixes"],
  ["other", "shell.release.other"],
] as const;

export function ReleaseNotesDialog({
  open,
  info,
  onClose,
  onUpdate,
}: {
  open: boolean;
  info: PlatformVersionInfo | null;
  onClose: () => void;
  /** Absent while an update is running. */
  onUpdate?: () => void;
}) {
  const { t } = useT();
  const [releases, setReleases] = useState<Release[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Reload when the versions move (new release, or the update finished).
  useEffect(() => {
    if (!open) return;
    let alive = true;
    setReleases(null);
    setError(null);
    api<{ releases: Release[] }>("GET", "/admin/release-notes")
      .then((r) => alive && setReleases(r.releases))
      .catch((e) => alive && setError(errorMessage(e)));
    return () => {
      alive = false;
    };
  }, [open, info?.current, info?.latest]);

  const pending = info?.update_available === true;
  return (
    <Dialog
      open={open}
      wide
      title={t("shell.release.title")}
      onClose={onClose}
      actions={
        <>
          <button className="btn btn-secondary" onClick={onClose}>
            {t("shell.release.close")}
          </button>
          {pending && onUpdate && (
            <button
              className="btn btn-primary"
              onClick={() => {
                onClose();
                onUpdate();
              }}
            >
              {t("shell.update.button")}
            </button>
          )}
        </>
      }
    >
      <p>
        {t("shell.release.current")}: <strong>{versionLabel(info?.current, info?.current_commit)}</strong>
        {pending && (
          <>
            <br />
            {t("shell.release.new")}: <strong>{versionLabel(info?.latest, info?.latest_commit)}</strong>
          </>
        )}
      </p>
      {error && <p role="alert">{error}</p>}
      {!error && releases === null && <Skeleton style={{ height: 120 }} />}
      {releases?.length === 0 && <p>{t("shell.release.empty")}</p>}
      {releases?.map((release) => (
        <section key={release.version} style={{ marginTop: 16 }}>
          <h3>
            {release.version}
            {release.date && ` · ${fmtDate(release.date)}`}
          </h3>
          {GROUPS.map(
            ([group, label]) =>
              release[group].length > 0 && (
                <div key={group} style={{ marginTop: 8 }}>
                  <strong>{t(label)}</strong>
                  <ul style={{ paddingLeft: 20 }}>
                    {release[group].map((change, i) => (
                      <li key={i}>
                        {change.scope && <code>{change.scope}</code>} {change.text}
                      </li>
                    ))}
                  </ul>
                </div>
              ),
          )}
        </section>
      ))}
    </Dialog>
  );
}
