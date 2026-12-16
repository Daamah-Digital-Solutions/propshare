import { Link } from "react-router-dom";
import { ArrowRight, Building2, ShieldCheck, TrendingUp, UserPlus, Wallet } from "lucide-react";

/**
 * "Start here": the investor's path, in order, right under the hero (client, 2026-12-16: a
 * visitor did not know where to begin). Each step opens the page where it is done; a page that
 * needs an account sends a visitor to sign in first.
 */
const steps = [
  {
    icon: UserPlus,
    title: "Create your account",
    text: "Sign up with your email in a minute.",
    to: "/auth",
  },
  {
    icon: ShieldCheck,
    title: "Verify your identity",
    text: "Complete KYC once to unlock investing.",
    to: "/kyc",
  },
  {
    icon: Wallet,
    title: "Fund your wallet",
    text: "Add money by card, bank transfer or crypto.",
    to: "/dashboard?tab=wallet",
  },
  {
    icon: Building2,
    title: "Invest in a property",
    text: "Choose a property and own your share from $100.",
    to: "/marketplace",
  },
  {
    icon: TrendingUp,
    title: "Earn returns",
    text: "Receive rental income and follow your portfolio.",
    to: "/dashboard?tab=returns",
  },
];

const GetStarted = () => (
  <section className="py-12 md:py-14 bg-background" data-testid="get-started">
    <div className="container mx-auto px-4">
      <div className="text-center max-w-2xl mx-auto mb-8">
        <span className="inline-block text-xs font-semibold uppercase tracking-wider text-accent mb-2">
          Start here
        </span>
        <h2 className="text-2xl md:text-3xl font-bold text-foreground">
          Start investing in 5 steps
        </h2>
      </div>

      <ol className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 lg:gap-4">
        {steps.map((step, i) => (
          <li key={step.title} className="relative">
            <Link
              to={step.to}
              className="group flex lg:flex-col items-center lg:items-start gap-4 lg:gap-3 h-full rounded-2xl border border-border bg-card p-4 lg:p-5 shadow-sm transition hover:border-primary/40 hover:shadow-md"
            >
              <div className="relative shrink-0">
                <div className="w-12 h-12 rounded-xl bg-primary/10 text-primary flex items-center justify-center">
                  <step.icon size={22} />
                </div>
                <span className="absolute -top-2 -end-2 w-6 h-6 rounded-full bg-primary text-primary-foreground text-xs font-bold flex items-center justify-center">
                  {i + 1}
                </span>
              </div>
              <div className="min-w-0 flex-1">
                <h3 className="font-semibold text-foreground leading-snug">{step.title}</h3>
                <p className="text-sm text-muted-foreground mt-0.5">{step.text}</p>
              </div>
              <ArrowRight
                size={18}
                className="shrink-0 text-muted-foreground transition group-hover:text-primary group-hover:translate-x-0.5 rtl:rotate-180 lg:hidden"
              />
            </Link>
          </li>
        ))}
      </ol>
    </div>
  </section>
);

export default GetStarted;
