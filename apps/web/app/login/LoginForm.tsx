"use client";

import { useActionState } from "react";

import { Button } from "@/lib/ui/Button";
import { sendSignInLink, type LoginState } from "./actions";

const START: LoginState = { status: "idle" };

export function LoginForm({ next }: { next: string }) {
  const [state, action, pending] = useActionState(sendSignInLink, START);

  if (state.status === "sent") {
    return (
      <p className="text-[15px] text-ink-2" role="status">
        A sign-in link is on its way to <strong className="text-ink">{state.email}</strong>. Open it on this device to continue.
      </p>
    );
  }

  return (
    <form action={action} className="flex flex-col gap-3">
      <input type="hidden" name="next" value={next} />
      <label htmlFor="email" className="text-small font-semibold">
        Email
      </label>
      <input
        id="email"
        name="email"
        type="email"
        autoComplete="email"
        required
        className="min-h-11 border border-line bg-surface px-3 text-[16px]"
      />
      {state.status === "error" ? (
        <p role="alert" className="text-small text-red-700">
          {state.message}
        </p>
      ) : null}
      <Button type="submit" busy={pending}>
        Email me a sign-in link
      </Button>
    </form>
  );
}
