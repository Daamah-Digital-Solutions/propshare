/** The listing state and the construction state, as the team names them. */
export const LISTING_STATE: Record<string, string> = {
  draft: "Draft",
  under_review: "Under review",
  active: "Active",
  funded: "Funded",
  closed: "Closed",
};
export const BUILD_STATE: Record<string, string> = {
  planned: "Planned",
  under_construction: "Under construction",
  completed: "Completed",
  ready: "Ready",
};

/** The kinds of a listing's documents. */
export const DOC_TYPE: Record<string, string> = {
  spv: "SPV document",
  agreement: "Agreement",
  legal: "Legal",
  financial: "Financial",
  valuation: "Valuation",
  insurance: "Insurance",
  due_diligence: "Due diligence",
  audit: "Audit",
  other: "Other",
};

/** Where an owner's submission stands (the admin desk's own states). */
export const SUBMISSION_STATE: Record<string, string> = {
  waiting_review: "Waiting for review",
  changes_requested: "Changes requested, waiting for the owner",
  not_submitted: "Draft, not submitted yet",
  draft: "Draft",
  listed: "Listed, open for investment",
  listed_funded: "Listed, fully funded",
  declined: "Not approved",
  closed: "Closed",
};

/** The developer profile fields shown in its file (the profile the listing editor saves). */
export const DEVELOPER_FIELD: Record<string, string> = {
  rating: "Rating",
  yearsExperience: "Years of experience",
  projectsCompleted: "Projects completed",
  verified: "Verified",
  website: "Website",
};
