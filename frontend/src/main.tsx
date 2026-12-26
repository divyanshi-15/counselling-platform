import React, { lazy } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import "./index.css";
import { Layout } from "@/components/Layout";
import { AuthProvider } from "@/lib/auth";
import { SiteProvider, useSite } from "@/lib/site";
import { Loading } from "@/components/states";
import Home from "@/pages/Home";

// Each page is its own download, so a visitor to the public site never fetches the clinical screens or the chart library.
const Availability = lazy(() => import("@/pages/therapist/Availability"));
const IntakeEditor = lazy(() => import("@/pages/therapist/IntakeEditor"));
const TherapistProfilePage = lazy(() => import("@/pages/therapist/Profile"));
const Directory = lazy(() => import("@/pages/Directory"));
const TherapistProfile = lazy(() => import("@/pages/TherapistProfile"));
const Legal = lazy(() => import("@/pages/Legal"));
const Login = lazy(() => import("@/pages/Login"));
const Signup = lazy(() => import("@/pages/Signup"));
const PracticePage = lazy(() => import("@/pages/PracticePage"));
const desk = (name: "DeskToday" | "DeskBook" | "DeskPayments" | "DeskJoin") => lazy(() => import("@/pages/desk/Desk").then((m) => ({ default: m[name] })));
const DeskToday = desk("DeskToday");
const DeskBook = desk("DeskBook");
const DeskPayments = desk("DeskPayments");
const DeskJoin = desk("DeskJoin");
const Owner = lazy(() => import("@/pages/owner/Owner"));
const PracticeSetup = lazy(() => import("@/pages/owner/Setup"));
const OwnerPayments = lazy(() => import("@/pages/owner/Sections").then((m) => ({ default: m.OwnerPayments })));
const OwnerCompanies = lazy(() => import("@/pages/owner/Sections").then((m) => ({ default: m.OwnerCompanies })));
const OwnerAddress = lazy(() => import("@/pages/owner/Sections").then((m) => ({ default: m.OwnerAddress })));
const OwnerPlan = lazy(() => import("@/pages/owner/Sections").then((m) => ({ default: m.OwnerPlan })));
const OwnerEnquiries = lazy(() => import("@/pages/owner/Sections").then((m) => ({ default: m.OwnerEnquiries })));
const JoinProgramme = lazy(() => import("@/pages/Programme").then((m) => ({ default: m.JoinProgramme })));
const CompanyReport = lazy(() => import("@/pages/Programme").then((m) => ({ default: m.CompanyReport })));
const CompanyInvoice = lazy(() => import("@/pages/CompanyInvoice").then((m) => ({ default: m.CompanyInvoice })));
const Launch = lazy(() => import("@/pages/owner/Launch"));
const Match = lazy(() => import("@/pages/Match"));
const ForPractices = lazy(() => import("@/pages/ForPractices"));
const CareRecord = lazy(() => import("@/pages/client/CareRecord"));
const OpenRecord = lazy(() => import("@/pages/OpenRecord"));
const Continue = lazy(() => import("@/pages/Continue"));
const Clients = lazy(() => import("@/pages/therapist/Clients"));
const Invitation = lazy(() => import("@/pages/therapist/Invitation"));
const Admin = lazy(() => import("@/pages/admin/Admin"));
const Contact = lazy(() => import("@/pages/Contact"));
const AdminContacts = lazy(() => import("@/pages/admin/Contacts"));
const AdminReview = lazy(() => import("@/pages/admin/Review"));
const ClientDashboard = lazy(() => import("@/pages/client/Dashboard"));
const Book = lazy(() => import("@/pages/client/Book"));
const Intake = lazy(() => import("@/pages/client/Intake"));
const Exercise = lazy(() => import("@/pages/client/Exercise"));
const BrainDump = lazy(() => import("@/pages/client/BrainDump"));
const ClientCall = lazy(() => import("@/pages/Call").then((m) => ({ default: m.ClientCall })));
const TherapistCall = lazy(() => import("@/pages/Call").then((m) => ({ default: m.TherapistCall })));
const skill = (name: "CheckIn" | "Insights" | "Journal" | "Journeys" | "Reminders") => lazy(() => import("@/pages/client/Skills").then((m) => ({ default: m[name] })));
const CheckIn = skill("CheckIn");
const Insights = skill("Insights");
const Journal = skill("Journal");
const Journeys = skill("Journeys");
const Reminders = skill("Reminders");
const ClientMessages = lazy(() => import("@/pages/Messages").then((m) => ({ default: m.ClientMessages })));
const TherapistMessages = lazy(() => import("@/pages/Messages").then((m) => ({ default: m.TherapistMessages })));
const Resource = lazy(() => import("@/pages/Resource"));
const ClientResources = lazy(() => import("@/pages/client/Resources"));
const TherapistResources = lazy(() => import("@/pages/therapist/Resources"));
const AdminPlans = lazy(() => import("@/pages/admin/Plans"));
const AdminActivity = lazy(() => import("@/pages/admin/Activity"));
const AdminReviews = lazy(() => import("@/pages/admin/Reviews"));
const ClientGroups = lazy(() => import("@/pages/client/Groups"));
const TherapistGroups = lazy(() => import("@/pages/therapist/Groups"));
const ClientGroupCall = lazy(() => import("@/pages/GroupCall").then((m) => ({ default: m.ClientGroupCall })));
const TherapistGroupCall = lazy(() => import("@/pages/GroupCall").then((m) => ({ default: m.TherapistGroupCall })));
const Sessions = lazy(() => import("@/pages/client/Sessions"));
const ClientPayments = lazy(() => import("@/pages/client/Payments"));
const TherapistPayments = lazy(() => import("@/pages/therapist/Payments"));
const Screening = lazy(() => import("@/pages/client/Screening"));
const Today = lazy(() => import("@/pages/therapist/Today"));
const Inbox = lazy(() => import("@/pages/therapist/Inbox"));
const Activity = lazy(() => import("@/pages/therapist/Activity"));
const Bookings = lazy(() => import("@/pages/therapist/Bookings"));
const BookingDetail = lazy(() => import("@/pages/therapist/BookingDetail"));
const TherapistClient = lazy(() => import("@/pages/therapist/Client"));
const Account = lazy(() => import("@/pages/Account"));
const NotFound = lazy(() => import("@/pages/NotFound"));
const ForgotPassword = lazy(() => import("@/pages/Password").then((m) => ({ default: m.ForgotPassword })));
const VerifyEmail = lazy(() => import("@/pages/Password").then((m) => ({ default: m.VerifyEmail })));
const ResetPassword = lazy(() => import("@/pages/Password").then((m) => ({ default: m.ResetPassword })));

/** At a practice's own web address the first page is that practice. */
function Front() {
  const site = useSite();
  if (!site) return <Loading />;
  return site.slug ? <PracticePage own={site.slug} /> : <Home />;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <SiteProvider><AuthProvider>
        <Routes>
          <Route element={<Layout />}>
            <Route path="/" element={<Front />} />
            <Route path="/privacy" element={<Legal />} />
            <Route path="/terms" element={<Legal />} />
            <Route path="/safety" element={<Legal />} />
            <Route path="/contact" element={<Contact />} />
            <Route path="/match" element={<Match />} />
            <Route path="/for-practices" element={<ForPractices />} />
            <Route path="/directory" element={<Directory />} />
            <Route path="/therapists/:id" element={<TherapistProfile />} />
            <Route path="/p/:slug" element={<PracticePage />} />
            <Route path="/login" element={<Login />} />
            <Route path="/signup" element={<Signup />} />
            <Route path="/forgot-password" element={<ForgotPassword />} />
            <Route path="/reset-password" element={<ResetPassword />} />
            <Route path="/verify-email" element={<VerifyEmail />} />
            <Route path="/account" element={<Account />} />
            <Route path="/client" element={<ClientDashboard />} />
            <Route path="/client/book/:therapistId" element={<Book />} />
            <Route path="/client/intake/:bookingId" element={<Intake />} />
            <Route path="/client/exercise/:assignmentId" element={<Exercise />} />
            <Route path="/client/brain-dump" element={<BrainDump />} />
            <Route path="/client/session/:bookingId" element={<ClientCall />} />
            <Route path="/resources/:id" element={<Resource />} />
            <Route path="/client/resources" element={<ClientResources />} />
            <Route path="/therapist/resources" element={<TherapistResources />} />
            <Route path="/admin/plans" element={<AdminPlans />} />
            <Route path="/admin/activity" element={<AdminActivity />} />
            <Route path="/admin/reviews" element={<AdminReviews />} />
            <Route path="/client/groups" element={<ClientGroups />} />
            <Route path="/client/group-session/:meetingId" element={<ClientGroupCall />} />
            <Route path="/therapist/groups" element={<TherapistGroups />} />
            <Route path="/therapist/group-session/:meetingId" element={<TherapistGroupCall />} />
            <Route path="/client/check-in" element={<CheckIn />} />
            <Route path="/client/journal" element={<Journal />} />
            <Route path="/client/journeys" element={<Journeys />} />
            <Route path="/client/insights" element={<Insights />} />
            <Route path="/client/reminders" element={<Reminders />} />
            <Route path="/client/sessions" element={<Sessions />} />
            <Route path="/client/invoices" element={<ClientPayments />} />
            <Route path="/client/invoices/:id" element={<ClientPayments />} />
            <Route path="/therapist/payments" element={<TherapistPayments />} />
            <Route path="/client/messages" element={<ClientMessages />} />
            <Route path="/client/messages/:userId" element={<ClientMessages />} />
            <Route path="/client/screening" element={<Screening />} />
            <Route path="/client/screening/:type" element={<Screening />} />
            <Route path="/therapist/messages" element={<TherapistMessages />} />
            <Route path="/therapist/messages/:userId" element={<TherapistMessages />} />
            <Route path="/therapist" element={<Today />} />
            <Route path="/therapist/inbox" element={<Inbox />} />
            <Route path="/therapist/activity" element={<Activity />} />
            <Route path="/therapist/availability" element={<Availability />} />
            <Route path="/therapist/intake-form" element={<IntakeEditor />} />
            <Route path="/therapist/profile" element={<TherapistProfilePage />} />
            <Route path="/therapist/bookings" element={<Bookings />} />
            <Route path="/therapist/bookings/:bookingId" element={<BookingDetail />} />
            <Route path="/therapist/session/:bookingId" element={<TherapistCall />} />
            <Route path="/therapist/clients/:clientId" element={<TherapistClient />} />
            <Route path="/desk" element={<DeskToday />} />
            <Route path="/desk/book" element={<DeskBook />} />
            <Route path="/desk/payments" element={<DeskPayments />} />
            <Route path="/front-desk" element={<DeskJoin />} />
            <Route path="/owner" element={<Owner />} />
            <Route path="/owner/payments" element={<OwnerPayments />} />
            <Route path="/owner/companies" element={<OwnerCompanies />} />
            <Route path="/owner/web-address" element={<OwnerAddress />} />
            <Route path="/owner/plan" element={<OwnerPlan />} />
            <Route path="/owner/enquiries" element={<OwnerEnquiries />} />
            <Route path="/join/:code?" element={<JoinProgramme />} />
            <Route path="/company-invoice" element={<CompanyInvoice />} />
            <Route path="/company-report" element={<CompanyReport />} />
            <Route path="/owner/setup/:id" element={<PracticeSetup />} />
            <Route path="/owner/launch/:id" element={<Launch />} />
            <Route path="/therapist/clients" element={<Clients />} />
            <Route path="/client/care-record" element={<CareRecord />} />
            <Route path="/care-record" element={<OpenRecord />} />
            <Route path="/continue" element={<Continue />} />
            <Route path="/invitation" element={<Invitation />} />
            <Route path="/admin" element={<Admin />} />
            <Route path="/admin/contact-messages" element={<AdminContacts />} />
            <Route path="/admin/review/:subject/:id" element={<AdminReview />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Routes>
      </AuthProvider></SiteProvider>
    </BrowserRouter>
  </React.StrictMode>,
);
