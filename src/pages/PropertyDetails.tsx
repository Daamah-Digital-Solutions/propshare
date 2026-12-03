import { useEffect, useState } from "react";
import { useParams, useSearchParams, Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Progress } from "@/components/ui/progress";
import { 
  ArrowLeft, 
  MapPin, 
  Building2, 
  TrendingUp, 
  Calendar,
  Users,
  Shield,
  FileText,
  Download,
  ChevronRight,
  Clock,
  CheckCircle,
  Info,
  Wallet,
  CreditCard,
  Coins,
  ArrowRight,
  Star,
  Bed,
  Bath,
  Maximize,
  Car
} from "lucide-react";
import PropertyGallery from "@/components/property/PropertyGallery";
import InvestmentCalculator from "@/components/property/InvestmentCalculator";
import InstallmentCalculator from "@/components/property/InstallmentCalculator";
import PropertyDocuments from "@/components/property/PropertyDocuments";
import PropertyTimeline from "@/components/property/PropertyTimeline";
import UnderConstructionView from "@/components/property/UnderConstructionView";
import { ExitButton } from "@/components/exit/ExitButton";
import { Loader2 } from "lucide-react";
import { assetUrl, brokerApi, propertyApi, type PropertyDetail } from "@/lib/api";
import { assetValue } from "@/lib/properties";
import { fundedPct, LIVE_REFRESH_MS } from "@/lib/funding";
import InvestmentModelSection from "@/components/property/InvestmentModelSection";
import DueDiligenceTab from "@/components/property/DueDiligenceTab";
import { textDir } from "@/lib/textDir";
import { InvestmentStrategyButton } from "@/components/property/InvestmentStrategyButton";

const READY_MODELS = new Set(["ready-income", "ready-portfolio"]);

// How an under-construction listing is bought (properties.offplan_payment): by the installment
// plan, in full (a project sold in phases), or whichever the investor picks.
type PayMode = "installments" | "full";
const PAY_MODES: { id: PayMode; label: string; hint: string }[] = [
  { id: "installments", label: "Installment plan", hint: "A down payment, then monthly" },
  { id: "full", label: "Pay in full", hint: "All your units now" },
];

// Build the view-model the page renders from a live PropertyDetail. Rich fields
// not held as columns live in `content`; everything degrades gracefully when a
// freshly created (owner) listing hasn't supplied them yet.
type Dict = Record<string, unknown>;
const asObj = (v: unknown): Dict => (v && typeof v === "object" ? (v as Dict) : {});
const asNum = (v: unknown): number | null => (typeof v === "number" ? v : null);
const asStr = (v: unknown): string => (typeof v === "string" ? v : "");

const toViewModel = (d: PropertyDetail) => {
  const c = asObj(d.content);
  const details = asObj(c.details);
  const spv = asObj(c.spv);
  const dev = asObj(c.developer);
  const fees = asObj(d.fees);
  const cFees = asObj(c.fees);
  const terms = asObj(c.terms);
  const isReady = READY_MODELS.has(d.model);
  return {
    id: d.id,
    title: d.title,
    subtitle: d.subtitle ?? "",
    location: d.location,
    status: d.status === "funded" ? "funded" : "open",
    type: isReady ? "ready" : "under_construction",
    images: (d.images?.length ? d.images : d.image ? [d.image] : []).map(assetUrl),
    bedrooms: asNum(details.bedrooms),
    bathrooms: asNum(details.bathrooms),
    area: asNum(details.area),
    parking: asNum(details.parking),
    propertyValue: assetValue(d),
    unitPrice: d.unit_price,
    minInvestment: d.minimum_investment,
    maxInvestment: asNum(details.maxInvestment) ?? d.total_value,
    expectedYield: d.expected_yield ?? d.target_yield ?? 0,
    capitalAppreciation: d.capital_appreciation ?? 0,
    totalReturn: d.total_return ?? 0,
    fundingProgress: fundedPct(d),
    fundingGoal: d.total_value,
    fundedAmount: d.funded_amount,
    investorsCount: d.investors_count,
    // Phase 15b — real, computed construction % (falls back to the legacy blob if absent).
    constructionProgress: d.construction_progress ?? asNum(c.constructionProgress) ?? 0,
    milestones: d.milestones ?? [],
    expectedCompletion: d.expected_completion ?? asStr(c.expectedCompletion),
    spv: {
      name: d.spv_name ?? asStr(spv.name),
      jurisdiction: asStr(spv.jurisdiction),
      registrationNumber: d.spv_registration ?? asStr(spv.registrationNumber),
      trustee: asStr(spv.trustee),
      auditor: asStr(spv.auditor),
    },
    developer: {
      name: asStr(dev.name) || d.developer_name || "—",
      // Built server-side by the same function that resolves /developers/:slug.
      slug: d.developer_slug ?? null,
      // No stock placeholder: when the listing has no logo the card shows an initial avatar.
      logo: assetUrl(asStr(dev.logo)),
      projectsCompleted: asNum(dev.projectsCompleted),
      rating: asNum(dev.rating),
    },
    description: d.description ?? "",
    amenities: (Array.isArray(details.amenities) ? details.amenities : []) as string[],
    // Per-listing commercial terms (optional, admin-editable via content.terms). Nothing is
    // invented: a missing term is simply not shown.
    terms: {
      distributionFrequency: asStr(terms.distributionFrequency),
      investmentTerm: asStr(terms.investmentTerm),
      exitOptions: asStr(terms.exitOptions),
    },
    // Platform/management/installment rates are overlaid by the backend from platform_settings
    // on every read; these fallbacks match settings_service.DEFAULTS and the sidebar calculator.
    // Performance/exit fees exist only when the listing declares them (content.fees).
    fees: {
      platformFee: asNum(fees.platform_fee) ?? 2.5,
      managementFee: asNum(fees.management_fee) ?? 1.0,
      installmentFee: asNum(fees.installment_fee) ?? 4.0,
      performanceFee: asNum(cFees.performance),
      exitFee: asNum(cFees.exit),
    },
  };
};

const PropertyDetails = () => {
  const { id } = useParams();
  // Admin preview-before-publish: a signed token in ?preview= lets a draft render exactly
  // as investors will see it (backend-verified, this property only, 24h).
  const [searchParams] = useSearchParams();
  const preview = searchParams.get("preview");

  const { data, isLoading, isError } = useQuery({
    queryKey: ["property", id, preview],
    queryFn: () => propertyApi.get(id as string, preview),
    enabled: !!id,
    // funding and investors move as people buy: the open page follows without a reload
    refetchInterval: LIVE_REFRESH_MS,
  });

  const propertyData = data ? toViewModel(data) : null;
  const [investmentAmount, setInvestmentAmount] = useState(0);
  // the investor's pick on a listing that offers both; ?pay=full arrives with a prepared order
  const [payChoice, setPayChoice] = useState<PayMode | null>(null);

  // An order prepared by the assistant arrives as ?units=N(&months=M): pre-fill the calculator,
  // bring it into view and (signed in, ready listing) open the review step — the last one
  // before payment. Paying stays the user's own click.
  const { isAuthenticated, user } = useAuth();
  const { data: brokerRates } = useQuery({
    queryKey: ["broker", "commission-rates"],
    queryFn: () => brokerApi.commissionRates(),
    enabled: user?.active_role === "broker",
  });
  const brokerRate = brokerRates?.items.find((r) => r.property_id === propertyData?.id)?.rate;
  const orderUnits = Number(searchParams.get("units") || 0);
  const orderMonths = searchParams.get("months") ?? undefined;
  const hasOrder = Number.isInteger(orderUnits) && orderUnits >= 1;
  const [orderApplied, setOrderApplied] = useState(false);
  // the review step of a prepared order opens once, not again each time the form remounts
  const [reviewShown, setReviewShown] = useState(false);
  useEffect(() => {
    if (!data || !hasOrder || orderApplied) return;
    // cents exactly: 3 units at $110.10 are 330.30, not 330.29999999999995
    setInvestmentAmount(Math.round(orderUnits * Number(data.unit_price) * 100) / 100);
    setOrderApplied(true);
    requestAnimationFrame(() =>
      document.getElementById("invest-panel")?.scrollIntoView?.({ behavior: "smooth", block: "start" }),
    );
  }, [data, hasOrder, orderUnits, orderApplied]);

  if (isLoading) {
    return (
      <div className="min-h-screen bg-background flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-primary" />
      </div>
    );
  }

  if (isError || !propertyData) {
    return (
      <div className="min-h-screen bg-background flex flex-col items-center justify-center gap-4 text-center px-4">
        <h1 className="text-2xl font-bold text-foreground">Property not found</h1>
        <p className="text-muted-foreground">
          This listing may have been removed or is not yet live.
        </p>
        <Link to="/marketplace">
          <Button>Back to Marketplace</Button>
        </Link>
      </div>
    );
  }

  const orderBanner =
    hasOrder && orderApplied ? (
      <div
        data-testid="assistant-order-banner"
        className="mb-3 rounded-xl border border-primary/30 bg-primary/5 px-4 py-3 text-sm text-foreground"
      >
        <div className="font-semibold text-primary">Prepared by PropShare AI</div>
        <div className="mt-0.5 text-xs text-muted-foreground">
          {orderUnits} units are filled in below. Review the total, then confirm payment yourself —
          nothing is charged before that.
        </div>
      </div>
    ) : null;

  const previewBanner =
    preview && data && data.status !== "active" && data.status !== "funded" ? (
      <div
        data-testid="preview-banner"
        className="mb-4 rounded-xl border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm text-amber-800"
      >
        <strong>Preview</strong> — this listing is <strong>{data.status.replace("_", " ")}</strong> and
        not visible to investors. This is exactly how the page will look once published.
      </div>
    ) : null;

  // Under-construction listings get their own page (the design the client knew, restored on
  // real data); ready listings keep this layout. Investing is the same calculators in both:
  // the installment plan, full payment, or the investor's pick of the two.
  if (data && propertyData.type === "under_construction") {
    const offered = data.offplan_payment ?? "installments";
    const payMode: PayMode =
      offered === "both"
        ? (payChoice ?? (searchParams.get("pay") === "full" ? "full" : "installments"))
        : offered;
    return (
      <>
        {previewBanner}
        <UnderConstructionView
          detail={data}
          preview={preview}
          fees={propertyData.fees}
          brokerRate={brokerRate}
          documentsPanel={<PropertyDocuments propertyId={propertyData.id} preview={preview} />}
          investPanel={
            <div id="invest-panel" className="scroll-mt-24">
              {orderBanner}
              {offered === "both" && (
                <div
                  className="mb-3 grid grid-cols-2 gap-1 rounded-xl border border-border bg-card p-1"
                  data-testid="pay-mode-switch"
                >
                  {PAY_MODES.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      aria-pressed={payMode === m.id}
                      onClick={() => setPayChoice(m.id)}
                      className={`rounded-lg px-3 py-2 text-left transition-colors ${
                        payMode === m.id ? "bg-primary text-primary-foreground" : "hover:bg-secondary"
                      }`}
                    >
                      <div className="text-sm font-semibold">{m.label}</div>
                      <div
                        className={`text-[11px] ${
                          payMode === m.id ? "text-primary-foreground/80" : "text-muted-foreground"
                        }`}
                      >
                        {m.hint}
                      </div>
                    </button>
                  ))}
                </div>
              )}
              {payMode === "full" ? (
                <InvestmentCalculator
                  propertyId={propertyData.id}
                  propertyData={propertyData}
                  investmentAmount={investmentAmount || propertyData.minInvestment}
                  setInvestmentAmount={setInvestmentAmount}
                  // a prepared FULL-payment order only: an order prepared for the plan
                  // (?months=) must not open a full-payment confirmation when the investor
                  // merely looks at the other way to pay
                  openReview={
                    orderApplied &&
                    !reviewShown &&
                    isAuthenticated &&
                    data.status === "active" &&
                    !orderMonths &&
                    (offered !== "both" || searchParams.get("pay") === "full")
                  }
                  onReviewOpened={() => setReviewShown(true)}
                  offplan
                />
              ) : (
                <InstallmentCalculator
                  propertyId={propertyData.id}
                  propertyData={propertyData}
                  investmentAmount={investmentAmount || propertyData.minInvestment}
                  setInvestmentAmount={setInvestmentAmount}
                  propertyTitle={propertyData.title}
                  initialDuration={orderMonths}
                />
              )}
            </div>
          }
          sidebarExtra={
            <div className="rounded-xl border bg-card p-4">
              <div className="text-sm font-semibold mb-1">Already own units in this property?</div>
              <p className="text-xs text-muted-foreground mb-3">
                Exit via the secondary market or through a liquidity provider — fully tracked in your dashboard.
              </p>
              <ExitButton
                variant="outline"
                className="w-full"
                label="Exit Ownership Position"
                initialPositionId={propertyData.id}
              />
            </div>
          }
        />
      </>
    );
  }

  const hasFeatures =
    propertyData.bedrooms != null ||
    propertyData.bathrooms != null ||
    propertyData.area != null ||
    propertyData.parking != null;

  const getStatusBadge = () => {
    const status = propertyData.status;
    if (status === "open") {
      return <Badge className="bg-success text-success-foreground">Open for Investment</Badge>;
    } else if (status === "funding") {
      return <Badge className="bg-warning text-warning-foreground">Funding Soon</Badge>;
    } else {
      return <Badge variant="secondary">Fully Funded</Badge>;
    }
  };

  return (
    <div className="min-h-screen bg-background">
      <main>
        {previewBanner}
        {/* Breadcrumb */}
        <div className="bg-secondary/30 border-b border-border">
          <div className="container mx-auto px-4 py-4">
            <div className="flex items-center gap-2 text-sm">
              <Link to="/" className="text-muted-foreground hover:text-foreground transition-colors">
                Home
              </Link>
              <ChevronRight size={14} className="text-muted-foreground" />
              <Link to="/marketplace" className="text-muted-foreground hover:text-foreground transition-colors">
                Marketplace
              </Link>
              <ChevronRight size={14} className="text-muted-foreground" />
              <span className="text-foreground font-medium">{propertyData.title}</span>
            </div>
          </div>
        </div>

        {/* Main Content */}
        <div className="container mx-auto px-4 py-8">
          {/* Back Button */}
          <Link 
            to="/marketplace" 
            className="inline-flex items-center gap-2 text-muted-foreground hover:text-foreground transition-colors mb-6"
          >
            <ArrowLeft size={18} />
            <span>Back to Properties</span>
          </Link>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
            {/* Left Column - Property Info */}
            {/* min-w-0 lets this grid column shrink below its content's min width on phones,
                otherwise the 5-tab strip widens the whole page and it scrolls sideways. */}
            <div className="lg:col-span-2 min-w-0 space-y-8">
              {/* Gallery */}
              <PropertyGallery images={propertyData.images} title={propertyData.title} />

              {/* Property Header */}
              <div>
                <div className="flex flex-wrap items-center gap-3 mb-3">
                  {getStatusBadge()}
                  {propertyData.type === "ready" ? (
                    <Badge variant="outline" className="border-success text-success">
                      <CheckCircle size={12} className="mr-1" />
                      Ready Property
                    </Badge>
                  ) : (
                    <Badge variant="outline" className="border-warning text-warning">
                      <Clock size={12} className="mr-1" />
                      Under Construction
                    </Badge>
                  )}
                  <InvestmentStrategyButton ready={propertyData.type === "ready"} />
                </div>
                
                <h1 className="text-3xl md:text-4xl font-bold text-foreground mb-2">
                  {propertyData.title}
                </h1>
                <p translate="no" dir={textDir(propertyData.subtitle)} className="text-lg text-muted-foreground mb-4">{propertyData.subtitle}</p>
                
                <div className="flex items-center gap-2 text-muted-foreground">
                  <MapPin size={18} />
                  <span>{propertyData.location}</span>
                </div>
              </div>

              {/* Property Features */}
              {hasFeatures && (
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
                  {[
                    { icon: Bed, label: "Bedrooms", value: propertyData.bedrooms },
                    { icon: Bath, label: "Bathrooms", value: propertyData.bathrooms },
                    { icon: Maximize, label: "Area", value: propertyData.area ? `${propertyData.area} sq ft` : null },
                    { icon: Car, label: "Parking", value: propertyData.parking },
                  ]
                    .filter((f) => f.value != null)
                    .map((feature, index) => (
                      <div key={index} className="bg-card rounded-xl p-4 border border-border text-center">
                        <feature.icon size={24} className="text-primary mx-auto mb-2" />
                        <div className="text-sm text-muted-foreground">{feature.label}</div>
                        <div className="font-semibold text-foreground">{feature.value}</div>
                      </div>
                    ))}
                </div>
              )}

              {/* Tabs */}
              <Tabs defaultValue="overview" className="w-full">
                <TabsList className="w-full justify-start bg-secondary/50 p-1 rounded-xl overflow-x-auto">
                  <TabsTrigger value="overview" className="rounded-lg">Overview</TabsTrigger>
                  <TabsTrigger value="financials" className="rounded-lg">Financials</TabsTrigger>
                  <TabsTrigger value="structure" className="rounded-lg">SPV Structure</TabsTrigger>
                  <TabsTrigger value="documents" className="rounded-lg">Documents</TabsTrigger>
                  <TabsTrigger value="due-diligence" className="rounded-lg">Due Diligence</TabsTrigger>
                  <TabsTrigger value="timeline" className="rounded-lg">Timeline</TabsTrigger>
                </TabsList>

                <TabsContent value="overview" className="mt-6 space-y-6">
                  {/* Description */}
                  <div>
                    <h3 className="text-xl font-semibold text-foreground mb-4">Property Description</h3>
                    <div translate="no" dir={textDir(propertyData.description)} className="prose prose-sm text-muted-foreground max-w-none whitespace-pre-line">
                      {propertyData.description}
                    </div>
                  </div>

                  {/* how this property makes its return, after purchase, on exit (client letter) */}
                  <InvestmentModelSection ready />

                  {/* Amenities */}
                  {propertyData.amenities.length > 0 && (
                  <div>
                    <h3 className="text-xl font-semibold text-foreground mb-4">Amenities</h3>
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                      {propertyData.amenities.map((amenity, index) => (
                        <div 
                          key={index} 
                          className="flex items-center gap-2 bg-secondary/50 rounded-lg px-4 py-3"
                        >
                          <CheckCircle size={16} className="text-primary flex-shrink-0" />
                          <span className="text-sm text-foreground">{amenity}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                  )}

                  {/* Developer */}
                  <div className="bg-card rounded-2xl p-6 border border-border">
                    <h3 className="text-xl font-semibold text-foreground mb-4">Developer</h3>
                    <div className="flex items-center gap-4">
                      {propertyData.developer.logo ? (
                        <img
                          src={propertyData.developer.logo}
                          alt={propertyData.developer.name}
                          className="w-16 h-16 rounded-xl object-cover"
                        />
                      ) : (
                        <div
                          aria-hidden
                          className="w-16 h-16 rounded-xl bg-primary/10 text-primary flex items-center justify-center text-xl font-semibold"
                        >
                          {propertyData.developer.name.charAt(0).toUpperCase()}
                        </div>
                      )}
                      <div className="flex-1">
                        <h4 className="font-semibold text-foreground">{propertyData.developer.name}</h4>
                        {(propertyData.developer.rating != null || propertyData.developer.projectsCompleted != null) && (
                          <div className="flex items-center gap-4 mt-1 text-sm text-muted-foreground">
                            {propertyData.developer.rating != null && (
                              <span className="flex items-center gap-1">
                                <Star size={14} className="text-warning fill-warning" />
                                {propertyData.developer.rating}
                              </span>
                            )}
                            {propertyData.developer.projectsCompleted != null && (
                              <span>{propertyData.developer.projectsCompleted} projects completed</span>
                            )}
                          </div>
                        )}
                      </div>
                      {propertyData.developer.slug ? (
                        <Button asChild variant="outline" size="sm">
                          <Link to={`/developers/${encodeURIComponent(propertyData.developer.slug)}`}>
                            View Profile
                          </Link>
                        </Button>
                      ) : (
                        <Button variant="outline" size="sm" disabled title="No developer is named on this listing">
                          View Profile
                        </Button>
                      )}
                    </div>
                  </div>
                </TabsContent>

                <TabsContent value="financials" className="mt-6 space-y-6">
                  {/* Key Metrics */}
                  <div className="grid sm:grid-cols-3 gap-4">
                    <div className="bg-gradient-hero rounded-2xl p-6 text-primary-foreground">
                      <TrendingUp size={24} className="mb-3" />
                      <div className="text-3xl font-bold mb-1">{propertyData.expectedYield}%</div>
                      <div className="text-primary-foreground/80">Expected Rental Yield</div>
                    </div>
                    <div className="bg-card rounded-2xl p-6 border border-border">
                      <Building2 size={24} className="text-primary mb-3" />
                      <div className="text-3xl font-bold text-foreground mb-1">{propertyData.capitalAppreciation}%</div>
                      <div className="text-muted-foreground">Est. Capital Appreciation</div>
                    </div>
                    <div className="bg-card rounded-2xl p-6 border border-border">
                      <Wallet size={24} className="text-accent mb-3" />
                      <div className="text-3xl font-bold text-foreground mb-1">{propertyData.totalReturn}%</div>
                      <div className="text-muted-foreground">Total Expected Return</div>
                    </div>
                  </div>

                  {/* Investment Details */}
                  <div className="bg-card rounded-2xl p-6 border border-border">
                    <h3 className="text-xl font-semibold text-foreground mb-4">Investment Details</h3>
                    <div className="grid sm:grid-cols-2 gap-4">
                      {[
                        { label: "Property Value", value: `$${propertyData.propertyValue.toLocaleString()}` },
                        {
                          label: "Unit Price",
                          value: propertyData.unitPrice ? `$${Number(propertyData.unitPrice).toLocaleString()}` : null,
                        },
                        // a broker sees what they earn on this property; nobody else does
                        { label: "Your Commission as a Broker", value: brokerRate ? `${brokerRate}% of the investment` : null },
                        { label: "Minimum Investment", value: `$${propertyData.minInvestment}` },
                        { label: "Maximum Investment", value: `$${propertyData.maxInvestment.toLocaleString()}` },
                        // Listing-specific terms are shown only when the listing declares them.
                        { label: "Distribution Frequency", value: propertyData.terms.distributionFrequency },
                        { label: "Investment Term", value: propertyData.terms.investmentTerm },
                        { label: "Exit Options", value: propertyData.terms.exitOptions },
                      ]
                        .filter((item) => item.value)
                        .map((item, index) => (
                        <div key={index} className="flex justify-between py-3 border-b border-border last:border-0">
                          <span className="text-muted-foreground">{item.label}</span>
                          <span className="font-medium text-foreground">{item.value}</span>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Fees */}
                  <div className="bg-card rounded-2xl p-6 border border-border">
                    <div className="flex items-center gap-2 mb-4">
                      <h3 className="text-xl font-semibold text-foreground">Fee Structure</h3>
                      <Info size={16} className="text-muted-foreground" />
                    </div>
                    <div className="space-y-3">
                      {[
                        { label: "Platform Fee", value: `${propertyData.fees.platformFee}%`, note: "One-time" },
                        { label: "Management Fee", value: `${propertyData.fees.managementFee}%`, note: "Annual" },
                        ...(propertyData.fees.performanceFee != null
                          ? [{ label: "Performance Fee", value: `${propertyData.fees.performanceFee}%`, note: "On profits" }]
                          : []),
                        ...(propertyData.fees.exitFee != null
                          ? [{ label: "Exit Fee", value: `${propertyData.fees.exitFee}%`, note: "On secondary sales" }]
                          : []),
                      ].map((fee, index) => (
                        <div key={index} className="flex items-center justify-between py-2">
                          <div>
                            <span className="text-foreground">{fee.label}</span>
                            <span className="text-sm text-muted-foreground ml-2">({fee.note})</span>
                          </div>
                          <span className="font-semibold text-foreground">{fee.value}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                </TabsContent>

                <TabsContent value="structure" className="mt-6 space-y-6">
                  <div className="bg-card rounded-2xl p-6 border border-border">
                    <div className="flex items-center gap-3 mb-6">
                      <div className="w-12 h-12 bg-primary/10 rounded-xl flex items-center justify-center">
                        <Shield size={24} className="text-primary" />
                      </div>
                      <div>
                        <h3 className="text-xl font-semibold text-foreground">SPV Structure</h3>
                        <p className="text-sm text-muted-foreground">Special Purpose Vehicle protecting your investment</p>
                      </div>
                    </div>

                    <div className="space-y-4">
                      {[
                        { label: "SPV Name", value: propertyData.spv.name },
                        { label: "Jurisdiction", value: propertyData.spv.jurisdiction },
                        { label: "Registration Number", value: propertyData.spv.registrationNumber },
                        { label: "Trustee", value: propertyData.spv.trustee },
                        { label: "Auditor", value: propertyData.spv.auditor },
                      ]
                        .filter((item) => item.value)
                        .map((item, index) => (
                        <div key={index} className="flex justify-between py-3 border-b border-border last:border-0">
                          <span className="text-muted-foreground">{item.label}</span>
                          <span className="font-medium text-foreground">{item.value}</span>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* SPV Benefits */}
                  <div className="grid sm:grid-cols-2 gap-4">
                    {[
                      {
                        icon: Shield,
                        title: "Asset Protection",
                        description: "Your investment is legally separated from platform operations"
                      },
                      {
                        icon: FileText,
                        title: "Clear Ownership",
                        description: "Your units are recorded in the central ownership ledger and represent ownership in the property SPV"
                      },
                      {
                        icon: Users,
                        title: "Governance Rights",
                        description: "Participate in major decisions affecting the property"
                      },
                      {
                        icon: TrendingUp,
                        title: "Tradeable Units",
                        description: "Sell your units on the secondary market, subject to platform rules"
                      },
                    ].map((benefit, index) => (
                      <div key={index} className="bg-secondary/50 rounded-xl p-4">
                        <benefit.icon size={20} className="text-primary mb-3" />
                        <h4 className="font-semibold text-foreground mb-1">{benefit.title}</h4>
                        <p className="text-sm text-muted-foreground">{benefit.description}</p>
                      </div>
                    ))}
                  </div>

                  {/* Link to full SPV page */}
                  <div className="text-center pt-4">
                    <Link to={`/spv-model/${propertyData.id}`}>
                      <Button variant="outline" className="gap-2">
                        <Info size={16} />
                        View Full SPV Details
                        <ChevronRight size={16} />
                      </Button>
                    </Link>
                  </div>
                </TabsContent>

                <TabsContent value="documents" className="mt-6">
                  <PropertyDocuments propertyId={propertyData.id} preview={preview} />
                </TabsContent>

                <TabsContent value="due-diligence" className="mt-6">
                  <DueDiligenceTab content={data?.content} propertyId={propertyData.id} preview={preview} />
                </TabsContent>

                <TabsContent value="timeline" className="mt-6">
                  <PropertyTimeline milestones={propertyData.milestones} />
                </TabsContent>
              </Tabs>
            </div>

            {/* Right Column - Investment Card */}
            <div className="lg:col-span-1">
              <div id="invest-panel" className="sticky top-24 scroll-mt-24 space-y-4">
                {orderBanner}
                {propertyData.type === "under_construction" ? (
                  <InstallmentCalculator
                    propertyId={propertyData.id}
                    propertyData={propertyData}
                    investmentAmount={investmentAmount || propertyData.minInvestment}
                    setInvestmentAmount={setInvestmentAmount}
                    propertyTitle={propertyData.title}
                    initialDuration={orderMonths}
                  />
                ) : (
                  <InvestmentCalculator
                    propertyId={propertyData.id}
                    propertyData={propertyData}
                    investmentAmount={investmentAmount || propertyData.minInvestment}
                    setInvestmentAmount={setInvestmentAmount}
                    openReview={orderApplied && !reviewShown && isAuthenticated && data?.status === "active"}
                    onReviewOpened={() => setReviewShown(true)}
                  />
                )}

                <div className="rounded-xl border bg-card p-4">
                  <div className="text-sm font-semibold mb-1">Already own units in this property?</div>
                  <p className="text-xs text-muted-foreground mb-3">
                    Exit via the secondary market or through a liquidity provider — fully tracked in your dashboard.
                  </p>
                  <ExitButton
                    variant="outline"
                    className="w-full"
                    label="Exit Ownership Position"
                    initialPositionId={propertyData.id}
                  />
                </div>
              </div>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
};

export default PropertyDetails;
