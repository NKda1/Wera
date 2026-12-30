import type { MetadataRoute } from "next";

import { publicUrl } from "@/lib/server/env";

export const dynamic = "force-dynamic";

export default function robots(): MetadataRoute.Robots {
  return {
    sitemap: `${publicUrl()}/sitemap.xml`,
    rules: {
      userAgent: "*",
      allow: "/",
      disallow: [
        "/admin",
        "/api/",
        "/auth/",
        "/cv",
        "/email/",
        "/jobs",
        "/login",
        "/onboarding",
        "/reset-password",
        "/review",
        "/settings",
        "/tracker",
        "/upskills",
      ],
    },
  };
}