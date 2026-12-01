// Sign in, create an account, or ask for a reset link. A plain form: it posts to the matching route,
// which sets the session and redirects (no client script needed).
export function LoginForm({ next, mode }: { next: string; mode: "signin" | "create" | "reset" }) {
  const creating = mode === "create";
  const resetting = mode === "reset";
  return (
    <form action={resetting ? "/auth/reset" : "/auth/password"} method="post" className="flex flex-col gap-3">
      {resetting ? null : <input type="hidden" name="next" value={next} />}
      {resetting ? null : <input type="hidden" name="intent" value={mode} />}
      <label htmlFor="email" className="text-small font-semibold">
        Email
      </label>
      <input id="email" name="email" type="email" autoComplete="email" required className="min-h-11 border border-line bg-surface px-3 text-[16px]" />
      {resetting ? null : (
        <>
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
        </>
      )}
      <button type="submit" className="min-h-11 bg-forest-700 px-4 font-semibold text-white">
        {creating ? "Create account" : resetting ? "Send reset link" : "Sign in"}
      </button>
    </form>
  );
}
