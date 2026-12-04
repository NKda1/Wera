"use client";

import { Component, Suspense, type ReactNode } from "react";
import { Button } from "@/lib/ui/Button";
import { Dialog } from "@/lib/ui/Dialog";

// 4 Dec (M4): a part of the shortlist that reads data streamed after first paint — a promise the
// page started and handed down, read with `use()`. While it is on its way the `fallback` shows;
// if it fails, `failed` shows in its place and the rest of the page carries on. Without this
// boundary a rejected promise would reach `app/error.tsx` and replace the whole screen, which is
// what a failed `sites` or `places` call used to do when the page awaited them up front.

class Boundary extends Component<{ failed: ReactNode; children: ReactNode }, { error: boolean }> {
  state = { error: false };

  static getDerivedStateFromError() {
    return { error: true };
  }

  render() {
    return this.state.error ? this.props.failed : this.props.children;
  }
}

export function Streamed({ children, fallback = null, failed }: { children: ReactNode; fallback?: ReactNode; failed: ReactNode }) {
  return (
    <Boundary failed={failed}>
      <Suspense fallback={fallback}>{children}</Suspense>
    </Boundary>
  );
}

/** What a dialog that needs streamed data opens as when that data failed: the person clicked for a
 *  dialog, so they get one, saying what went wrong, rather than a note somewhere down the page. */
export function DialogError({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  return (
    <Dialog
      open
      onClose={onClose}
      size="sm"
      title={title}
      description={children}
      footer={
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    />
  );
}
