// Sign in with email and password, or create an account. A plain form: it posts to /auth/password,
// which sets the session and redirects (no client script needed).
export function LoginForm({ next, mode }: { next: string; mode: "signin" | "create" }) {
  const creating = mode === "create";
  return (
    <form action="/auth/password" method="post" className="flex flex-col gap-3">
      <input type="hidden" name="next" value={next} />
      <input type="hidden" name="intent" value={mode} />
      <label htmlFor="email" className="text-small font-semibold">
        Email
      </label>
      <input id="email" name="email" type="email" autoComplete="email" required className="min-h-11 border border-line bg-surface px-3 text-[16px]" />
      <label htmlFor="password" className="text-small font-semibold">
        Password
      </label>
      <input
        id="password"
        name="password"
        type="password"
        autoComplete={creating ? "new-password" : "current-password"}
        minLength={8}
        required
        className="min-h-11 border border-line bg-surface px-3 text-[16px]"
      />
      <button type="submit" className="min-h-11 bg-forest-700 px-4 font-semibold text-white">
        {creating ? "Create account" : "Sign in"}
      </button>
    </form>
  );
}
