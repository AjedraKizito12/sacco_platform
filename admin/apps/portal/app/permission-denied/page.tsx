import { Button, Card } from "@sacco/ui";
import { Lock } from "lucide-react";
import Link from "next/link";

export default function PermissionDenied() {
  return (
    <main className="mx-auto grid min-h-screen max-w-2xl place-items-center p-8">
      <Card className="w-full p-10 text-center">
        <Lock
          size={48}
          strokeWidth={1.75}
          className="mx-auto mb-4 text-[var(--icon-default)]"
          aria-hidden
        />
        <h1 className="mb-2 text-[var(--text-h3)] font-semibold">
          Your roles don&apos;t let you open this page
        </h1>
        <p className="mb-6 text-[var(--text-secondary)]">
          Ask your admin if you need it. A change to your roles applies straight away.
        </p>
        <Button asChild>
          <Link href="/">Back to dashboard</Link>
        </Button>
      </Card>
    </main>
  );
}
