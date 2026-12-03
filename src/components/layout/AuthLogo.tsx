import { Link } from "react-router-dom";

/**
 * The real Capimax PropShare logo above the sign-in, registration and account pages
 * (client 2026-12-03: these pages showed a green "C" square instead of the logo).
 * The white logo stands in on the dark theme, where the dark one would vanish.
 */
export function AuthLogo() {
  return (
    <Link to="/" className="inline-block mb-6" aria-label="Capimax PropShare">
      <img
        src="/capimax-logo.png"
        alt="Capimax PropShare"
        className="h-12 sm:h-14 w-auto mx-auto dark:hidden"
      />
      <img
        src="/capimax-logo-white.png"
        alt=""
        aria-hidden="true"
        className="hidden h-12 sm:h-14 w-auto mx-auto dark:block"
      />
    </Link>
  );
}

export default AuthLogo;
