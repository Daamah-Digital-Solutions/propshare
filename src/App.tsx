import { Suspense, lazy } from "react";
import { Toaster } from "@/components/ui/toaster";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import { AuthProvider } from "@/contexts/AuthContext";
import { ReinvestProvider } from "@/contexts/ReinvestContext";
import { ProtectedRoute } from "@/components/auth/ProtectedRoute";
import { MainLayout } from "@/components/layout/MainLayout";
import PWAInstallPrompt from "@/components/pwa/PWAInstallPrompt";
import PWAServiceWorker from "@/components/pwa/PWAServiceWorker";
import AssistantMount from "@/components/assistant/AssistantMount";

// Eagerly load the homepage for fast initial load
import Index from "./pages/Index";

// Lazy load all other pages for code splitting
const Marketplace = lazy(() => import("./pages/Marketplace"));
const PropertyDetails = lazy(() => import("./pages/PropertyDetails"));
const SamplePropertyDetails = lazy(() => import("./pages/SamplePropertyDetails"));
const InvestorDashboard = lazy(() => import("./pages/InvestorDashboard"));
const SecondaryMarket = lazy(() => import("./pages/SecondaryMarket"));
const OwnerDashboard = lazy(() => import("./pages/OwnerDashboard"));
const DeveloperDashboard = lazy(() => import("./pages/DeveloperDashboard"));
const LiquidityDashboard = lazy(() => import("./pages/LiquidityDashboard"));
const LiquidityProviderMarket = lazy(() => import("./pages/LiquidityProviderMarket"));
const MyTickets = lazy(() => import("./pages/MyTickets"));
const TicketDetail = lazy(() => import("./pages/TicketDetail"));
const ExitMechanisms = lazy(() => import("./pages/ExitMechanisms"));
const PropertyTypes = lazy(() => import("./pages/PropertyTypes"));
const ConstructionModelPage = lazy(() => import("./pages/ConstructionModelPage"));
const BrokerDashboard = lazy(() => import("./pages/BrokerDashboard"));
const Notifications = lazy(() => import("./pages/Notifications"));
const Messages = lazy(() => import("./pages/Messages"));
const Partners = lazy(() => import("./pages/Partners"));
const HowItWorks = lazy(() => import("./pages/HowItWorks"));
const SPVModel = lazy(() => import("./pages/SPVModel"));
const Fees = lazy(() => import("./pages/Fees"));
const Auth = lazy(() => import("./pages/Auth"));
const InstallApp = lazy(() => import("./pages/InstallApp"));
const Support = lazy(() => import("./pages/Support"));
const Disclaimer = lazy(() => import("./pages/Disclaimer"));
const Legal = lazy(() => import("./pages/Legal"));
const Terms = lazy(() => import("./pages/Terms"));
const Privacy = lazy(() => import("./pages/Privacy"));
const RiskDisclosure = lazy(() => import("./pages/RiskDisclosure"));
const PlatformRules = lazy(() => import("./pages/PlatformRules"));
const KYCVerification = lazy(() => import("./pages/KYCVerification"));
const AccountSettings = lazy(() => import("./pages/AccountSettings"));
const RoleApplication = lazy(() => import("./pages/RoleApplication"));
const AboutCapimaxPropShare = lazy(() => import("./pages/AboutCapimaxPropShare"));
const Reports = lazy(() => import("./pages/Reports"));
const LpReports = lazy(() => import("./pages/LpReports"));
const FAQ = lazy(() => import("./pages/FAQ"));
const VerificationCenter = lazy(() => import("./pages/VerificationCenter"));
const VerifyCertificate = lazy(() => import("./pages/VerifyCertificate"));
const DeveloperProfile = lazy(() => import("./pages/DeveloperProfile"));
const EstateClaim = lazy(() => import("./pages/EstateClaim"));
const AuthCallback = lazy(() => import("./pages/AuthCallback"));
const ResetPassword = lazy(() => import("./pages/ResetPassword"));
const VerifyEmail = lazy(() => import("./pages/VerifyEmail"));
const ConfirmEmailChange = lazy(() => import("./pages/ConfirmEmailChange"));
const NotFound = lazy(() => import("./pages/NotFound"));
const ControlCenter = lazy(() => import("./pages/control/ControlCenter"));

const queryClient = new QueryClient();

// Loading fallback component
const PageLoader = () => (
  <div className="flex items-center justify-center min-h-[50vh]">
    <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary"></div>
  </div>
);

const App = () => (
  <QueryClientProvider client={queryClient}>
    <AuthProvider>
      <ReinvestProvider>
        <TooltipProvider>
          <Toaster />
          <Sonner />
          <BrowserRouter>
            <PWAInstallPrompt />
            <PWAServiceWorker />
            <AssistantMount />
            <MainLayout>
              <Suspense fallback={<PageLoader />}>
                <Routes>
                  <Route path="/" element={<Index />} />
                  <Route path="/marketplace" element={<Marketplace />} />
                  <Route path="/property/:id" element={<PropertyDetails />} />
                  <Route path="/property-sample/:slug" element={<SamplePropertyDetails />} />
                  <Route
                    path="/dashboard"
                    element={
                      <ProtectedRoute roles={["investor"]}>
                        <InvestorDashboard />
                      </ProtectedRoute>
                    }
                  />
                  <Route path="/secondary-market" element={<SecondaryMarket />} />
                  <Route
                    path="/owner-dashboard"
                    element={
                      <ProtectedRoute roles={["owner"]}>
                        <OwnerDashboard />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/developer-dashboard"
                    element={
                      <ProtectedRoute roles={["owner"]}>
                        <DeveloperDashboard />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/liquidity-dashboard"
                    element={
                      <ProtectedRoute roles={["liquidity_provider"]}>
                        <LiquidityDashboard />
                      </ProtectedRoute>
                    }
                  />
                  <Route path="/liquidity-market" element={<LiquidityProviderMarket />} />
                  <Route path="/exit-mechanisms" element={<ExitMechanisms />} />
                  <Route path="/property-types" element={<PropertyTypes />} />
                  <Route path="/properties/:model" element={<ConstructionModelPage />} />
                  <Route
                    path="/broker-dashboard"
                    element={
                      <ProtectedRoute roles={["broker"]}>
                        <BrokerDashboard />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/notifications"
                    element={
                      <ProtectedRoute>
                        <Notifications />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/messages"
                    element={
                      <ProtectedRoute>
                        <Messages />
                      </ProtectedRoute>
                    }
                  />
                  <Route path="/partners" element={<Partners />} />
                  <Route path="/how-it-works" element={<HowItWorks />} />
                  <Route path="/spv-model" element={<SPVModel />} />
                  <Route path="/spv-model/:propertyId" element={<SPVModel />} />
                  <Route path="/fees" element={<Fees />} />
                  <Route path="/auth" element={<Auth />} />
                  <Route path="/auth/callback/:provider" element={<AuthCallback />} />
                  <Route path="/reset-password" element={<ResetPassword />} />
                  <Route path="/verify-email" element={<VerifyEmail />} />
                  <Route path="/confirm-email-change" element={<ConfirmEmailChange />} />
                  <Route path="/install" element={<InstallApp />} />
                  <Route path="/support" element={<Support />} />
                  <Route
                    path="/support/tickets"
                    element={
                      <ProtectedRoute>
                        <MyTickets />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/support/tickets/:id"
                    element={
                      <ProtectedRoute>
                        <TicketDetail />
                      </ProtectedRoute>
                    }
                  />
                  <Route path="/disclaimer" element={<Disclaimer />} />
                  <Route path="/legal" element={<Legal />} />
                  <Route path="/terms" element={<Terms />} />
                  <Route path="/privacy" element={<Privacy />} />
                  <Route path="/risk-disclosure" element={<RiskDisclosure />} />
                  <Route path="/platform-rules" element={<PlatformRules />} />
                  <Route
                    path="/kyc"
                    element={
                      <ProtectedRoute>
                        <KYCVerification />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/reports"
                    element={
                      <ProtectedRoute roles={["investor"]}>
                        <Reports />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/lp-reports"
                    element={
                      <ProtectedRoute roles={["liquidity_provider"]}>
                        <LpReports />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/settings"
                    element={
                      <ProtectedRoute>
                        <AccountSettings />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/roles/apply/:role"
                    element={
                      <ProtectedRoute>
                        <RoleApplication />
                      </ProtectedRoute>
                    }
                  />
                  <Route path="/about-capimax-propshare" element={<AboutCapimaxPropShare />} />
                  <Route path="/faq" element={<FAQ />} />
                  <Route path="/verification-center" element={<VerificationCenter />} />
                  {/* public: the page an investment certificate's QR code opens */}
                  <Route path="/verify/:code" element={<VerifyCertificate />} />
                  <Route path="/developers/:slug" element={<DeveloperProfile />} />
                  {/* public: a person an account holder named reports a death and claims */}
                  <Route path="/estate-claim" element={<EstateClaim />} />
                  {/* staff only: the server checks the role, the account and two-factor sign-in */}
                  <Route
                    path="/control-center/*"
                    element={
                      <ProtectedRoute>
                        <ControlCenter />
                      </ProtectedRoute>
                    }
                  />
                  {/* ADD ALL CUSTOM ROUTES ABOVE THE CATCH-ALL "*" ROUTE */}
                  <Route path="*" element={<NotFound />} />
                </Routes>
              </Suspense>
            </MainLayout>
          </BrowserRouter>
        </TooltipProvider>
      </ReinvestProvider>
    </AuthProvider>
  </QueryClientProvider>
);

export default App;
