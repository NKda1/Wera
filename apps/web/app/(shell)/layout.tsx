import { AppShell } from "@/lib/ui/AppShell";

// The app's own screens get the navigation. Sign-in, password reset and the auth routes sit outside
// this group, so they show none of it.
export default function ShellLayout({ children }: { children: React.ReactNode }) {
  return <AppShell>{children}</AppShell>;
}
