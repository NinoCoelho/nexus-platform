import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { MarkdownLink, VaultSessionScope, vaultUrlTransform } from "../../chat/VaultLink";

/** Markdown com links `vault://` abrindo o popup da nota. */
export default function Md({ children, sessionId }: { children: string; sessionId?: string | null }) {
  return (
    <VaultSessionScope sessionId={sessionId}>
      <div className="ad-md">
        <ReactMarkdown remarkPlugins={[remarkGfm]} urlTransform={vaultUrlTransform} components={{ a: MarkdownLink }}>
          {children}
        </ReactMarkdown>
      </div>
    </VaultSessionScope>
  );
}
