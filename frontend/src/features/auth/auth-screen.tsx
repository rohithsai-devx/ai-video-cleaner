import { ThemeToggle } from "@/ui/theme-toggle";
import { Wordmark } from "@/ui/wordmark";
import { AuthForm } from "./auth-form";
import type { AuthMode } from "./auth-messages";

export function AuthScreen({ mode, next }: { mode: AuthMode; next?: string }) {
  return (
    <main className="flex min-h-dvh flex-col bg-canvas text-ink">
      <header className="flex h-16 items-center justify-between border-b border-line bg-ed-chrome px-5 sm:px-8">
        <Wordmark />
        <ThemeToggle />
      </header>
      <div className="grid flex-1 place-items-center px-5 py-12 sm:px-8">
        <section className="w-full max-w-[460px] rounded-2xl border border-line bg-surface p-6 shadow-xl sm:p-10">
          <AuthForm mode={mode} next={next} />
        </section>
      </div>
    </main>
  );
}
