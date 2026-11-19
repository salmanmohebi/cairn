/** Small "Privacy · Terms of use" links for footers and forms (no heavy imports: the auth
 * layout shows it on every page). */
import { Link } from "react-router";

export function LegalLinks({ className }: { className?: string }) {
  return (
    <span className={className}>
      <Link to="/privacy" className="hover:text-fg hover:underline">
        Privacy
      </Link>
      {" · "}
      <Link to="/terms" className="hover:text-fg hover:underline">
        Terms of use
      </Link>
    </span>
  );
}
