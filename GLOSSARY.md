# Treadwell Proposal Tool

How Treadwell turns an inbound opportunity into a priced, customer-approved proposal for floor-coating and concrete-floor work, and tracks it until it is won, handed off or lost.

## Language

### Work

**Project**:
Everything Treadwell is pricing under one name and one address. A Project has at least one Scope.
_Avoid_: Draft, group, bid (as the unit)

**Project key**:
What says which Project a Proposal belongs to: its scope group when it is a live member of one (an archived scope, or a Test scope in a real Project, is not: the board draws it as its own Proposal), else the parent Proposal it was made from (Create Multiple Proposals), else the Proposal itself. Everything on one Project has the same key, so news about one Project can be kept together in one place (the bell's Notification card, #967).
_Avoid_: Group id, home (on its own), thread

**Project's estimator**:
The person a Project is with: its assigned estimator, else whoever created it, else whoever published its Proposal. An unsent Project is read from its own saved data; a sent one from the portal's row, where an assignment made from the board lands. The board shows this name on every card.
_Avoid_: Owner (the Customer is the owner on a Direct job), assignee (that is only the first of the three)

**Scope**:
One separately priced, separately approvable piece of a Project, with its own Estimate and its own Proposal. An ordinary bid is a Project with a single Scope.
_Avoid_: Sibling, draft, room (a Scope may cover several rooms), option

**Work type**:
What kind of work a Scope's Base bid is: Polish, Epoxy, Combo (Epoxy and Polish together) or Gyp. Seal and Leveling are not Work types; they are only ever Options.
_Avoid_: Job type

### Pricing and paperwork

**Estimate**:
The internal pricing of one Scope, whatever file it is kept in. Several Scopes' Estimates may share one workbook.
_Avoid_: Takeoff, sheet

**Base bid**:
The main work a Proposal prices. Each Scope has exactly one; a Combo Base bid is Epoxy and Polish priced as one.

**Option**:
An extra priced on the same Proposal that the Customer may add to the Base bid. An Option is never approved on its own; anything approved on its own is a Scope.
_Avoid_: Alternate, add-on

**Scope of work**:
The part of a Proposal that describes the work Treadwell will do.
_Avoid_: Scope (on its own), scope notes

**Proposal**:
The customer-facing document for one Scope, sent to the Customer through the portal.
_Avoid_: Quote

**Bid**:
The tax-inclusive price a Proposal offers for its Scope.
_Avoid_: Quote, lump sum

### People and pipelines

**Customer**:
Whoever receives and approves a Proposal: the owner on a Direct job, the general contractor on a GC job.
_Avoid_: Client

**Lead**:
An inbound opportunity that has not yet become a Project.
_Avoid_: Prospect

**Direct**:
The pipeline for Projects where the Customer is the owner.

**GC**:
The pipeline for Projects where the Customer is a general contractor.

### The bell

**Bell**:
The notifications button at the top of every signed-in page, BD pages included, and the panel it opens. Each person has their own: what one person reads, sees or dismisses never changes anybody else's (#969).
_Avoid_: Inbox (the Lead inbox is a page), feed (that is the route behind it)

**Notification card**:
One line in a person's Bell for one subject: a Project (all its news, keyed on its Project key), a Basisboard opportunity, a Lead, and so on. It shows the newest thing that happened, "and N more", and when it really happened, in Central. Something new on it marks it unread and brings it back to the top, even after a Dismiss.
_Avoid_: Notification (on its own: that is one event for one person), row, item

**Urgent**, **Normal**, **Info**:
A notification's level. Urgent and Normal count in the Bell's badge; Info is listed and never counted. A card takes the highest level among its unread events.
_Avoid_: Severity, priority, high/medium/low

**Seen**:
The Bell's badge has been cleared up to the newest thing the open panel showed. Seen is not read: the card stays unread until it is opened or marked read. Anything found after the panel was drawn is still new, however long ago it happened.
_Avoid_: Viewed (that is a Customer opening a Proposal)

**Dismiss**:
Taking one Notification card off your own Bell (it counts as read) until something new happens on it.
_Avoid_: Delete, archive (that is a Project)

**Unanswered question**:
A Customer's question on a Proposal with no later staff text reply. An out-of-office reply is never a question, and the portal's own signed-contract message is never an answer. After 4 Office hours with no reply it is raised again as Urgent, for the Project's estimator and the Estimating head; a question at 4:30 PM Friday reaches that at 10:30 AM Monday. A typed staff reply, or Handled, clears it (#975).
_Avoid_: Unread message (unread is the board's count of new Customer messages), overdue question

**Handled**:
The button on a Notification card holding an Unanswered question, for one answered another way, such as a phone call. It marks the Project's questions read for everyone they went to, and no question asked before it is raised again; a later question gets its own 4 Office hours. It stays on the card after you read it, while the question still waits. Different from Mark read, which is only your own (#975).
_Avoid_: Resolved, done (Done is a BD salesperson's mark on This Week)

**Mine**, **All team**:
The Bell's two views. Mine, where it opens, is your own Notification cards: the news routed to you. All team is the newest news on every page you may open (your role's page access and Special permissions, a BD role for BD items, the System alerts list for system alerts), for looking: it never changes your badge, and a card that is not yours has nothing to mark read or dismiss (#970).
_Avoid_: Everyone, all (on its own), team feed

**Role list**:
One of the people lists the Bell routes by, kept on the Notification Sending page by an admin: Billing, Company owner, Estimating head, BD and System alerts. An approval goes to the Project's estimator, Billing and the Company owner; a Basisboard move to the Estimating head. A role list never sends an email of its own (#970); what it gets is emailed only as any Urgent email or System alert is (#976, #977).
_Avoid_: Group, team, roster (the roster is who the portal emails)

**Estimating head**:
The person on the Estimating head role list (Kyle): Basisboard and Lead news, and every Unanswered question after 4 Office hours (#975), go to them.
_Avoid_: Estimating lead (a Lead is an inbound opportunity), lead estimator

**Billing**:
The people on the Billing role list (Kylene): approvals, deposit details and the money steps, a deposit still not in 7 days after approval, and a Revision that cleared an approval after the deposit details were sent or the deposit was received (#975).
_Avoid_: Accounting, finance

**Company owner**:
The person on the Company owner role list (Will): approvals, deposits, and a job Won by hand, Handed off or put On hold.
_Avoid_: Owner (on a Direct job the Customer is the owner), boss

**Over budget and Behind alert**:
The Urgent notification for a job on Project Analytics whose flags change after the 7:30 AM Daily refresh read Raken fresh: it goes Behind or Over budget, a second flag joins the first, or a flag that had cleared comes back. It goes once per change to the Company owner, the Estimating head and the job's Foreman, and the card shows How far off. When every flag a job had has cleared, the same people get one Info item, "Back on track" (Hanz, 2026-12-28); one flag clearing while the other stays tells nobody; How far off growing is not a change; a job whose Raken budget was not read, or that is not linked, keeps the flags it had, and so does a job left off one morning's list (for up to 30 days). "Refresh now" never sends one itself, but one pressed before 7:30 counts as that day's check (Hanz, 2026-12-28), and a weekend run's waits until Monday 7 AM (#978).
_Avoid_: Budget alert, overrun warning

**Foreman directory**:
The admin-only list on the Notification Sending page of each Foreman as written in the brackets of a calendar bar, with their email, any other spellings, and whether they have a Treadwell sign-in. A bar's Foreman matches ignoring case and spaces, and each spelling belongs to one Foreman. A Foreman with no sign-in is emailed the Over budget and Behind alert at once and has no Bell card; a Foreman on the calendar who matches nothing is a Normal item for the admin, once per name (#978).
_Avoid_: Crew list, foreman roster (the roster is who the portal emails)

**Office hours**:
Monday to Friday, 7 AM to 5 PM Central; holidays count, for now. The Bell reads Basisboard and the Lead inbox, and the Lead autopilot scores Leads, only in office hours (#973). An Unanswered question is counted in office hours: one asked at 7 PM Friday starts counting at 7 AM Monday (#975).
_Avoid_: Workday (a weekday inside a job's Duration), business hours

**Quiet hours**:
Monday to Friday 8 PM to 7 AM Central, and all of Saturday and Sunday. Some staff emails wait them out: the Urgent email and the portal's Customer-message emails to staff (a chat question, an email reply, a follow-up worker note) wait until the next weekday 7 AM. A Customer's own emails are never held, and the other portal step emails (sent, approved, deposits, contacts) go at once. The Bell card still shows the real time (#976).
_Avoid_: Office hours (the opposite clock, used for counting), night mode, do not disturb

**Urgent email**:
The email sent for an Urgent notification still unread 15 minutes after the Bell got it, once per person, through the portal's staff alert endpoint and naming its notify step. Nobody the portal already emailed about the same moment gets it, and Quiet hours hold it until 7 AM, when it goes only if the card is still unread. A person on a role list with no Treadwell account at all gets it at once and has no card; a paused or removed account gets nothing (#976). ACH refused and a signed contract not built or saved are never held by Quiet hours, and a System alert goes at once by its own path (#977).
_Avoid_: Alert email, reminder (that is the Follow-up cadence)

**System alert**:
An Urgent notification for the System alerts list only, about the tools themselves rather than a Project: the Claude sign-in expired, the Raken or Google calendar sign-in expired, BasisBoard cut us off, BasisBoard or the portal down 30 minutes, the portal's follow-up worker stopped, or a scheduled backup (12 PM and 4 PM on weekdays) that left no success stamp 2 hours after its start. It is emailed at once, day or night, straight from the tool through its own Resend key, so it still goes when the portal is down. One per outage; when the source works again the card is closed and an Info line says so. The admin's other items ride the same list: Normal for the morning Raken refresh failing and a new account's first sign-in, Info for a role or access change, a change to a Notification role list included (#977).
_Avoid_: Error, incident, outage email

**Staff-event outbox**:
The portal's list of moments staff need to hear about, written where each one happens, with who did it (the Customer, staff or the system) and when: a Proposal sent, opened, Approved, reopened or closed Lost, a Customer's status answer, a deposit step, contacts, a Customer message, a Proposal deleted, and the follow-up worker's "Follow-ups done" and each "Decide the other scopes" reminder, and a Revision that cleared an approval after the deposit details were sent or the deposit was received (#975). Since #977 it also holds what failed: a Proposal email that failed, bounced or was marked spam, a staff reply's email, a deposit invoice, a signed contract not built or saved, ACH refused, a Customer's email the portal could not file, a team email that missed people, and follow-up emails that keep failing. A row about no one Proposal has an empty Proposal id and lands on a System card. The Bell reads it in order, so a Customer's steps are never guessed from a snapshot (#974). An out-of-office reply and a restore write nothing.
_Avoid_: Event log (the tool's own Projects history), feed

### Access and privacy

**Special permission**:
Something only an admin can do, given to one named person without making them an admin, by ticking a box on the Admin page's Special permissions card. Most are a tab (the tab and every admin-only edit in it); See full bank numbers is the one that is not.
_Avoid_: Role (that is the whole group), access level

**See full bank numbers**:
The Special permission that lets a person press Show on a Customer's deposit and see its full routing and account numbers; billing (Kylene) holds it. The admin can always do it. Everyone else sees only the last four digits and no Show button, and the server refuses them.
_Avoid_: Reveal permission, bank access

**Bank-number look**:
One press of Show on a deposit's bank numbers, allowed or refused, kept as a row in History: who, when and which deposit (by its deposit id; the row names no project), never the numbers. A look whose row cannot be written does not happen; the numbers stay hidden. The allowed row is written before the portal answers, so an allowed look the portal then fails (unknown deposit, portal down) gets a second row saying it could not load, and History never counts it as a look.
_Avoid_: Reveal log, audit line (the old log line was lost on every deploy)

### Scheduling

**Project Analytics**:
Treadwell's per-job view of what the crews' schedule planned against what Raken recorded, and of labor against budget.
_Avoid_: Project Calendar (its old name), ops calendar, schedule (that is only its calendar tab)

**Plan vs Actual**:
The Project Analytics view that sets each job's plan from the Treadwell Projects calendar beside what Raken recorded for it. Only all-day events on the calendar are jobs; one with a time of day, such as a weekly meeting, is left out of Project Analytics and still shows on the Schedule. A job with a Punch on the calendar is left out of it entirely, so its figures never get mixed up with the main work's: it is not listed, counted, totalled or downloaded, and the page says how many such jobs were left out, with any Punch that matches no job counted apart, since it is no job.
_Avoid_: Dashboard, report

**Schedule**:
The Project Analytics tab that shows the Treadwell Projects calendar itself. Not a name for Project Analytics as a whole.
_Avoid_: Calendar view

**Foremen**:
The Project Analytics tab that shows which Foremen brought finished jobs in under budget this year. A job counts once today (Central) is after its Deadline and its Actual hours are below its Budgeted hours (Raken's budget, every cost code added up); running and over-budget jobs are not on it at all. A job two Foremen shared counts wholly for the one with the most Budgeted workdays on it. Jobs with a Punch, Not linked jobs, jobs with no budget in Raken, jobs whose Raken budget was not read, jobs whose Actual hours Raken has not been read for (from their Start through their Deadline) and jobs naming no Foreman are left out, each counted by its reason. A job is never shown on part of its hours. The count of jobs with no budget in Raken opens a list of them; a job counts once its budget is added in Raken and read. The budgets of jobs that are only on this tab are read once a Central day.
_Avoid_: Leaderboard, ranking, scorecard

**Duration**:
The stretch of days a job is booked for on the Treadwell Projects calendar, from its start date through its last day. Every bar on that calendar is one, coloured by its job's Work type.

**Deadline**:
The end of the last day of a job's Duration: the work must be finished by then. The calendar's Deadlines are the only deadlines a job has.
_Avoid_: Due date, end date

**Job number**:
The number a Project receives once it is going ahead, such as 26.125, used to name it on the Treadwell Projects calendar and in accounting.
_Avoid_: Project number, project #, job no.

**Mobilization**:
One continuous stretch of a crew on site for a job. A job may take several Mobilizations ("1st Mob", "2nd Mob").
_Avoid_: Mob (in writing), phase, visit

**Punch**:
A short Mobilization after the main work to fix or finish items on the Customer's punch list. A Punch always belongs to an earlier job. A job with a Punch anywhere on the calendar is left out of Plan vs Actual, whether its main work is finished or still running with the Punch booked later; a Punch that matches no job is left out on its own and counted apart from the jobs left out.
_Avoid_: Touch-up

**Crew size**:
How many people a Mobilization puts on site each workday. On Project Analytics, the job's figure is its Budgeted crew size.
_Avoid_: Headcount, guys

**Foreman**:
The person running a job on site.
_Avoid_: Crew lead, lead (that is an inbound opportunity)

### Labor

**Workday**:
A Monday to Friday day inside a Duration. Weekends are never workdays.
_Avoid_: Business day, working day

**Budgeted hours**:
The labor hours a job is allowed in all: its budget in Raken, every cost code added up (travel included), read at each refresh. Never our estimate. A job has none when Raken has no budget for it or its cost codes add up to 0 ("No budget in Raken"), and it is then never Over budget. A budget that could not be read keeps the last one read; with none ever read, the job says "Raken budget not read". A job Not linked to Raken has no Budgeted hours.
_Avoid_: Budget, Budgeted hours (total), Labor budget (the budget report's dollar column), allotted hours

**Hours a day**:
How many hours one crew member's Workday counts for in Booked hours and Projected total hours: one number, the same for everyone, 8 unless an admin changes it (over 8 hours a day, or 40 a week, is overtime). Every figure built from it is a single figure.
_Avoid_: Shift length, hours range

**Budgeted workdays**:
The Workdays the calendar books for a job so far: each Monday to Friday its Mobilizations cover, up to yesterday, a day booked on two bars counted once. Set against the Actual workdays to tell whether a job is Behind.
_Avoid_: Workdays booked so far, planned days

**Budgeted crew size**:
How many people the calendar puts on a job each Workday: the Crew size of its Mobilization running today, else the one that started most recently, else the next one to start. Set against the Actual crew size.
_Avoid_: Planned crew, Crew size planned

**Booked hours**:
The labor hours the schedule implies for a job so far: each Mobilization's Workdays up to yesterday, times that Mobilization's Crew size, times the Hours a day, added up. Compared against Actual hours to tell whether a job is on plan. The name is just Booked hours; that it counts up to yesterday is said in its explanation, never added to the name (Hanz, 2026-12-14). Not the job's Budgeted hours, which are its whole allowance from its budget in Raken.
_Avoid_: Booked hours so far, Budgeted hours (that is Raken's budget), Planned hours, scheduled hours, expected hours

**Actual hours**:
The labor hours recorded against a job on Raken time cards so far.
_Avoid_: Spent hours, logged hours

**Actual workdays**:
The Budgeted workdays on which Raken time cards recorded any hours for the job. Set against the Budgeted workdays to tell whether a job is Behind.
_Avoid_: Days clocked in, days worked, attendance

**Actual crew size**:
How many people Raken time cards put on a job on an average Actual workday: the distinct people with hours on each of those days, added up, divided by the Actual workdays. Set against the Budgeted crew size.
_Avoid_: On site, headcount, guys, crew on site

**Projected total hours**:
The labor hours a job is projected to take in all, worked out by Treadwell every morning: its Actual hours plus its Projected additional hours. A job with nothing left on its calendar and every day read from Raken is projected at its Actual hours. All bars with one Job number, phases included, count as one job; a job with a Punch is left out of Plan vs Actual. A short note from Claude explains a job that is Behind or Over budget; it never changes the numbers.
_Avoid_: Forecast, estimated hours

**Projected additional hours**:
The labor hours still to come on a job, from the calendar alone: the Workdays ahead (from today) on its calendar bars, each up to that bar's own last day, times that bar's Crew size (its Budgeted crew size) times the Hours a day (8 unless an admin changes it; the same number counts for Booked hours), plus the plan of any Workday before today that Raken has not been read for yet. Every bar counts at its own Crew size, the one running today too; the people on site never change it. The days ahead start today because Actual hours stop at yesterday: Raken is read each morning, so today counts once, at its plan. A job with nothing left on its calendar and every day read from Raken has none left (0); a bar with no Crew size adds none. A job with no Projected total hours has no Projected additional hours either.
_Avoid_: Remaining hours, hours to go, forecast

**Over/under**:
Budgeted hours minus Projected total hours for a job. Below zero, the job is projected to go over budget.
_Avoid_: Variance, gain or loss

**Behind**:
A job with fewer Actual workdays than Budgeted workdays: a booked Workday was missed. Fewer hours than planned on its own does not make a job Behind. A job can be Behind and Over budget at once.
_Avoid_: Late, slipping

**Over budget**:
A job whose Projected total hours are above its Budgeted hours, so its Over/under is below zero.
_Avoid_: In the red, overrun

**Hours under**:
For a finished job that came in under budget: its Budgeted hours minus its Actual hours. A Foreman's Hours under on the Foremen tab are their jobs' Hours under added up.
_Avoid_: Savings, hours saved, variance

**% under**:
Hours under as a share of the Budgeted hours. For a Foreman, the Hours under of all their jobs divided by the Budgeted hours of all those jobs, never an average of the jobs' own percents. Whole percents; a small amount above zero reads "<1%", never "0%".
_Avoid_: Savings rate, efficiency

**How far off**:
How far a flagged job is from its plan. For a job Behind: the booked days missed as a share of the Budgeted workdays, and the hours those days were booked for (each missed day's budgeted crew, every Crew size booked that day together, times the Hours a day, added up), as "9% behind · 48 h". For a job Over budget: how far its Projected total hours are past its Budgeted hours, as a share of them and in hours, as "3% over · 12 h". A job with both shows both; any other job a dash. Whole percents and hours; a small amount above zero reads "<1%", never "0%".
_Avoid_: Variance, slippage

**On plan**:
A job linked to Raken that is neither Behind nor Over budget. A job with no Budgeted hours can be On plan; whether it is Over budget is then unknown. A job whose Raken budget was not read is not On plan: whether it has Budgeted hours is not known.

**Job note**:
One plain line from Claude under a row that is Behind or Over budget, explaining it from that row's own numbers only, such as "Actual crew size averaged 3 a day against a Budgeted crew size of 6; 2 booked days missed and about 60 hours over budget." Every flagged row gets one after a refresh that read Raken. A job with a Punch is left out of Plan vs Actual, so it never gets a note. Every number in a note is one of the row's own numbers on the page (hours and days as whole numbers), never a new one, and it always reads with its unit: hours as hours, days as days. A note never adds a number, a percent, a day of the week or a date of its own ("a day late", "an hour a day" and "on Monday" are all out). A note never changes a number. It shows only while the row's numbers are still the ones it was written from. A flagged row has no note when Claude cannot be reached, or when what Claude wrote breaks any of these rules.
_Avoid_: Comment, AI summary, explanation

**Not linked**:
A job on the calendar with no Raken project carrying its Job number, so there is nothing to compare its plan with.
_Avoid_: Unmatched, missing

**In Raken, not on the calendar**:
A Raken project with time cards in the last two weeks whose Job number belongs to no job on the Treadwell Projects calendar: crews are clocking in to work the schedule does not show. Listed apart in Plan vs Actual and never counted with the jobs. A job with a Punch is still on the calendar (it is only left out of the list), so its Raken project is never here.
_Avoid_: Orphan, unscheduled job

**Last week**:
The latest Monday to Friday that is over, in Central time: the week before this one, or on a Saturday or Sunday, the week just ended. Plan vs Actual sets its Booked hours for the week (each Workday booked that week times its Crew size times the Hours a day) against its Actual hours, each added up over the jobs linked to Raken: the two figures for one window across those jobs, not one job's Booked hours up to yesterday, and not the jobs' Budgeted hours.
_Avoid_: Past 7 days, the last five workdays

**Summary strip**:
The row above the Plan vs Actual list: how many jobs are On plan, Behind, Over budget and Not linked (a job Behind and Over budget is counted under both), Last week's hours, and the Budgeted hours and Projected total hours added up over the linked jobs that have Budgeted hours. Pressing a count shows only its jobs. Until Raken is read, the counts are not known. A job with a Punch is in none of it.
_Avoid_: Dashboard, KPI bar, scorecard

**Daily refresh**:
The "Refresh now" step run by the tool itself once a day at 7:30 AM Central: it reads the Treadwell Projects calendar and Raken. A run that fails keeps the last good numbers on screen with their "as of" time.
_Avoid_: Sync, cron job, nightly import

**Snapshot**:
One listed Plan vs Actual row's figures (a Project; a job with a Punch is never listed, so never kept) as a good refresh worked them out, with its Job note when it has one, kept once per row per day in Central; a later good refresh the same day replaces it. Kept so trends can be shown later.
_Avoid_: History, backup, log

### Outcomes

Each outcome belongs to one Scope. A Project has no outcome of its own.

**Approved**:
The Customer has approved a Scope's Proposal.

**Won**:
A Scope that was marked won by hand, or approved with its deposit settled. A won job stays on the Active board until it is Handed off. Won is the stronger state: Approved alone does not make a Scope Won.

**Handed off**:
A won job that has been given to operations. This is the only outcome that takes a Won job off the Active board.

**Lost**:
A dead deal, whatever stage it died at. A job that was Won and then cancelled counts as Lost only. A Scope becomes Lost only when a person decides it, never because another Scope of its Project was Approved.

**BD CRM**:
The business-development section of the proposal tool, where salespeople keep their contacts and work their weekly calls. It is in beta.
_Avoid_: BD tool, bd.wetreadwell.com (its old separate home), Troy's list

**BD role**:
What a person can do inside the BD CRM: salesperson, assistant, manager, admin or super admin. It is separate from whether they can see the BD CRM at all.
_Avoid_: BD permission, BD access

**BD login**:
A person's account inside the BD CRM, one row in its people table, which carries their BD role. It is active or turned off; a turned-off BD login opens nothing in the BD CRM. A proposal-tool admin has no BD login unless the BD CRM's people table gives them one, and only a BD super admin changes an admin's BD login.
_Avoid_: BD user, BD account (that is a company)

**BD account**:
A company Treadwell is developing business with, holding every person we can reach there. Several people at one company are one BD account.
_Avoid_: Customer (that is who approves a Proposal), client, company record, starred account (accounts have no star since 2026-12-15; a Primary contact is a person)

**BD contact**:
One person under a BD account, with the name, phone and email a salesperson reaches them by.
_Avoid_: Lead (that is an incoming request for a bid), prospect

**Account owner**:
The salesperson who owns the most BD contacts at a BD account, shown on its Contacts row with "+N" when N other salespeople own someone there too. Contacts owned by a manager or an admin are counted at the account but do not make that person its owner. On a tie it is whichever of them logged the latest live talk at the account.
_Avoid_: Account manager, main contact or primary contact (that is a person at the company)

**Last live talk**:
The latest call where someone talked, meeting or hosted event with anyone at a BD account, BD or maintenance contact. Voicemails, missed calls, emails, texts and notes never count.
_Avoid_: Last contact, last touch, last activity

**Last connection**:
The latest live talk, meeting or hosted event with a contact, or the latest email or text they sent us: the last time something moved forward. Emails and texts we sent, voicemails, calls nobody answered and notes never count. This Week shows it on every row, the Contacts page on every person and the contact page beside its details, as a date.
_Avoid_: Last contact, last touch, last activity (the Last live talk is a different date, used by the score)

**Possible duplicate**:
A BD contact who may be the same person as one already in the BD CRM, because they share a company name (once cleaned of endings such as LLC), an email or a phone number. Add contact warns about them before saving; the new contact is saved anyway, flagged with the first match, and an assistant or BD admin clears the flag.
_Avoid_: Duplicate contact, likely duplicate (that is two BD accounts that may be one company)

**Likely duplicate accounts**:
Two BD accounts whose names are the same once cleaned of endings such as LLC, of punctuation and of short forms such as "Const.", so they may be one company. An assistant or BD admin merges them into one, or marks them Not the same for good, in the "Duplicate companies" section of BD's Admin page, where each pair reads "Same company?" (since 2026-12-02; the Contacts page shows none of it; the section was called "Same account?" until 2026-12-08). A phone or email domain they share is shown as a hint, but never makes a pair on its own.
_Avoid_: Possible duplicate (that is one person). The BD Admin page shows them as Duplicate companies.

**Merged account**:
A BD account whose people were all moved into another BD account by a merge, each keeping their owner. It is kept, marked with who merged it and when, and hidden from the Contacts page, its search and Add contact, and nobody can edit it. Every merge can be undone, with no time limit, which brings it back as it was: from the merge's toast, or from Recently merged in the "Duplicate companies" section of BD's Admin page, where Merge and Not the same are too (moved there from the Contacts page's Possible duplicates filter on 2026-12-02). The code and its event log call this a company merge (company_merged, merge_companies), the database table's word.
_Avoid_: Deleted account, duplicate account

**Cut-over copy**:
The one command that moves BD's data from the old BD CRM's own database into the proposal tool on cut-over day, and back again for a rollback. It proves with each table's row count and checksum that nothing was lost, and that the old database did not change while it ran.
_Avoid_: Migration (that is a change to the schema), import (that is a Workbook import), sync

**Cut-over record**:
The file the cut-over copy writes when it moves BD's data in: each table's row count and checksum in the old database, and the time. The way back first checks the old database still matches it. It holds no contact's details.
_Avoid_: Backup (that is a database dump), log

**Carried BD-only state**:
What the proposal tool knows about BD accounts that the old BD CRM has no place for: which accounts were merged away, into which, by whom and when, and which pairs were kept separate. A rollback saves it next to the old BD CRM's data, where the old app never looks, and the next move back into the proposal tool puts it back. An account that gained people in the old app meanwhile is not marked merged again, so nobody is hidden; it is listed instead. The database calls it bd_carry.
_Avoid_: Backup, leftover data

**Logged entry**:
A call, voicemail, meeting, hosted event, email, text or note in a BD contact's history. An email or text is logged as "I sent it" (the default) or "They sent it"; only one they sent moves their Last connection, and the history says which ("Email from Dana", "Email to Dana"). The person who logged it can change its words, and who sent an email or text; a BD admin can change or delete any.
_Avoid_: Activity, interaction (the API's word for it), log

**Company history**:
What a BD contact's History shows on the BD contact page (the heading stays "History"; this is not the tool's Projects "History"): every logged entry with anyone at their BD account, BD or maintenance, plus the Gmail draft and round-email draft lines, each tagged with the person's name, made while that person was at the account. Changes to one person's record (added, confirmed, a found email, primary, owner, cadence, Custom cadence return week) stay on that person's own History, and a person's own page also keeps the entries they made at a previous company. A switch shows Everyone or only this person.

**Name tag**:
The person's name on each entry in Company history: plain for the person whose page it is, and one coloured tag, the same colour for all of them, for anyone else at the account.

**Archived account**:
A BD account put to sleep, with every person at it and all their history kept. While it is archived nobody there is ever due, it is out of the cadence, and it is on no list: not the Weekly 10, not Give me another, not This Week. An open row it had on This Week is taken off; that row is not Done. Nobody can be added to it, a Workbook import skips it, and an email draft to anyone there is refused with "Restore <Company> first." It cannot be merged, or moved between BD accounts and Maintenance accounts, until it is restored. It is listed on the Contacts page's Archived tab, with who archived it, when and why, and it leaves the Done tab. Restore puts it back on the tab it came from, and its cadence starts fresh from the restore day, not from its last talk; restored the same week, its row on this week's list comes back open. It is archived with "Archive company" on any contact page there, after a confirm that names the company and how many people are at it and asks an optional "Why?". Only the account's owner or a BD admin archives or restores it. Potential BD Contacts still shows a person at it, marked "<Company> is archived in BD", with "Restore <Company> first" in place of Add to BD. One person is never archived on their own: archive their company, or Delete them for good (Hanz, 2026-12-15).
_Avoid_: Archived contact (there is no archive for one person), deleted account, inactive account, closed account

**Delete for good**:
Erasing a BD contact, for example a duplicate person at a company, with everything that was only theirs: their logged entries, recorded-call transcripts, suggestions, This Week task and duplicate flags. Only the salesperson who owns them or a BD admin can do it, from the trash icon beside their name on the Contacts page, on an opened This Week row or the contact page's Delete for good button, after a confirm. Their company stays, even with nobody left. One activity-log line stays, saying who deleted whom, at which company, on which day. It cannot be undone; archiving their company can.
A whole BD account can be deleted for good too: the account, any account merged into it and every person at them go, each person as above. It asks first, naming the account and everyone there, and if anyone is added, taken off or swapped before it is confirmed, nothing is deleted. Only the account's owner or a BD admin can do it, one account at a time, never several at once. One activity-log line stays, saying who deleted which account, how many people, on which day.
_Avoid_: Archive (that puts a whole BD account to sleep, keeps the history and can be undone), remove, trash

**Maintenance account**:
A company Treadwell already works for, kept in touch with a follow-up every 120 days instead of the weekly BD calls. A whole BD account becomes one, or goes back, with every person at it. A company not in BD yet can also start as one from Potential BD Contacts, with Add as maintenance: the company is made with the person under it, on the Maintenance tab, and its account type is left blank. A person added there whose company is already a Maintenance account joins it as maintenance. Made one mid-week, it adds nothing to This Week: its due follow-ups come up on a later Friday's Weekly 10, within the three maintenance rows, most overdue first. It can be given a Start week, so a batch of new Maintenance accounts does not all fall due at once. Each person's 120 days run from their own last Real conversation or the last round's email To them (#994), so our own voicemail, unanswered call, email or text no longer restarts the clock; entries dated before release day still restart it the old way. Its No-answer email waits for 2 Unanswered tries, which can fall in different weeks, and only tries made while the person tried is due count; the BD admin sets the number on the BD Admin page. After the first, its row stays open with a "1 of 2 tries" chip. The code and its event log call this a company move (company_moved, move_company), the database table's word; a company move moves a BD account.
_Avoid_: maintenance contact (that is one person at it), customer

**Start week**:
The Monday-to-Sunday week from which a Maintenance account's first follow-up comes up on This Week. Before that week nobody there is due, whatever their history, and the account is on no list; from that week the usual rule applies, so the Weekly 10 built the Friday before already takes it. Once a person has a Real conversation, or the round's email goes To them, their next one is due 120 days later (#994); a start week still ahead keeps holding it back until that week. The account's owner or a BD admin sets or clears it from the account's menu on the Maintenance tab, which shows "First follow-up: week of Dec 14" while it is ahead; any day picked counts as its week's Monday. Setting a later week takes the account's follow-ups off this week's list; clearing it adds nothing mid-week. It stays with the account if the account goes back to BD, so made a Maintenance account again, a start week still ahead holds it back again, and the row says so. An account with no start week behaves as before.
_Avoid_: Start date (it is a week, kept as its Monday), Return week (that is when Custom cadence brings a company back on one salesperson's list), due date (that is the 120-day date)

**Pace counts from**:
The day a salesperson's pace on This Week starts from. Each person has their own, set by an admin on BD Admin; nobody's moves anyone else's. The pace counts the rows they marked Done on This Week from that day to today, in the BD CRM only; a row is one company in one week, so a company Done in two weeks counts twice. Touches no longer count, and nothing brought in by a Workbook import does (Hanz, 2026-12-15: "we are not ahead"; the 71 touches RJ had before Dec 7 were meetings imported from his spreadsheet, and made him look 45 ahead). Their goal is ten companies a week from that day to December 31 (Hanz, 2026-12-15): 55 for 2026 counted from Mon, Nov 23, and 520 for a whole year. "Today's pace" is the same ten a week for the days so far. Their Done before the CRM is added to the count. The bar is green and says Ahead at or above Today's pace, amber and says Close when it is less than 10% below it, and red and says Behind further below. No date, or a date from an earlier year, means January 1 of this year, so every New Year starts the full year again unless an admin gives someone a later date in the new year. A date later than today owes nothing until it arrives. Everyone counted from Mon, Dec 7, 2026 (Hanz, 2026-12-11), because nobody used the BD CRM before December. RJ's counts from Mon, Nov 23, 2026 (Hanz, 2026-12-15), because he worked those two weeks before he used the CRM; they count through his Done before the CRM.
_Avoid_: Start week (that is a Maintenance account's), start date (too vague), pace start (the field's name, not what people read)

**Done before the CRM**:
How many companies a salesperson finished before they used the BD CRM, for weeks they worked but never logged. A BD admin sets it for each person on BD Admin, beside their Pace counts from; it is 0 unless set. The pace adds it to the companies they marked Done, and the bar's caption says "includes 20 done before the CRM". It counts only in the year of their Pace counts from date, so it stops on January 1 when the full year starts again. RJ's is 20, for the weeks of Nov 23 and Nov 30, 2026 (Hanz, 2026-12-15).
_Avoid_: Starting balance, carried-in count, offset, imported touches (a Workbook import never counts in the pace)

**This Week**:
A salesperson's BD home page: their Calls to check at the top, when they have any, then their Weekly 10, their Maintenance follow-ups that are due, any companies added with Give me another, and their pace for the year. It shows one row per company, which opens to the people there that the salesperson owns, with the person to call first on top: the best-scoring Primary contact when there is one. The company line has Custom cadence, Done and a menu, and no Call: pressing it opens the people, and each person's line has its own Call. Logging a call, voicemail, meeting, hosted event, email or text never takes a row off: the salesperson does, with Done or Custom cadence, and archiving the company takes its row off too. A BD manager or admin chooses whose week to look at; an assistant's BD home is Contacts instead.
_Avoid_: Home page, dashboard, the list

**Contacts page**:
The BD CRM page that lists BD accounts on four tabs, BD accounts, Maintenance accounts, Archived and Done, each company row opening to its people. The Archived tab lists every Archived account with who archived it, when and why, and Restore. The Done tab lists the companies marked Done that are waiting to come back. A search opens the account a person is at, on the right tab, with them highlighted. A company's menu makes it a Maintenance account or moves it back. A company row with a Return week says "Back on This Week the week of <date>" among its flags, naming the salesperson when it is not the row's owner, and its menu has Change return week and Clear return week for that salesperson or a BD admin (Hanz, 2026-12-22). It is an assistant's BD home.
_Avoid_: Contact list, people list, address book

**Weekly 10**:
The ten rows a salesperson is given to call in one Monday-to-Sunday week: first the Carried-over rows from last week, then up to three due Maintenance follow-ups (most overdue first), then BD companies by score to fill the ten, split as evenly as the room allows between new and follow-up (new takes the odd one). Companies with the same score come in a random order that stays the same all week and changes the next week, so a list imported A to Z is not worked from the A's down. A company takes at most one row, led by its best-scoring Primary contact, or by its best-scoring person when it has none, and it is new only while nobody there has had a live talk. A row is done only when the salesperson marks it Done, maintenance rows included; logging a call, voicemail, meeting, hosted event, email or text never closes it (Hanz, 2026-12-15). "N of 10 done" counts the rows marked Done, and the list never refills itself when one is done or taken off.
_Avoid_: The 10, weekly list, weekly-10, Troy's list. (The BD Admin page calls its Friday batch settings "Weekly call list" and its by-hand button "Make a weekly list now"; elsewhere say Weekly 10.)

**Done**:
A salesperson's own mark that a row on This Week is finished for the week, from the Done button on the row, on Next up or on the contact page. It is the only thing that makes a row done: logging never does, and neither does saving the No-answer email (Hanz, 2026-12-15). After that save, the pop-up's Saved view offers **Mark <Company> Done**, the same Done in one click, which is never pressed for the salesperson (Hanz, 2026-12-21). It works on maintenance rows too. It logs nothing. The CRM keeps who pressed it, and the row, the contact page and the Done tab say "Done by <name>"; a row closed by a logged call before 2026-12-15 has no name. Undo puts the row back open. "N of 10 done" and the pace count it.
_Avoid_: Closed, cleared, completed, "Done, nothing to log" (the menu's old wording, from when a logged call also closed a row)

**Done tab**:
The Contacts page tab that lists the companies marked Done, newest first, each with "Done <date> by <name>" and when it comes back: "Back on This Week the week of <date>" when the salesperson set a Return week for it on that list, else a Maintenance account shows the week it comes back, and a BD account shows "Due again from <date>", or "Due, waiting for a spot on the 10" once that date has passed and the list had no room. For a BD account held off after its round's email, the date is the later of its cadence date and the day the hold-off ends, so it never says "Due" while the Weekly 10 and Give me another still skip it (#995). A company leaves the tab when it lands on a This Week list again, or when it is archived. Undo works there only in the week it was marked Done. Its dates come from the cadence or the Return week and cannot be edited there (Hanz, 2026-12-15); a Return week is changed on the contact page or the BD accounts tab. A line whose No-answer email is still unsaved also says "Email to write" (#991).
_Avoid_: Done list, history, finished, completed accounts

**Friday batch**:
How a Weekly 10 is made: every Friday at 4 PM the BD CRM builds each salesperson's list for the next week. The rows still open on this week's list carry over to the top of it, then come the due Maintenance follow-ups and BD companies, to make ten. A BD admin can also make one by hand from This Week. A salesperson has one Friday batch a week.
_Avoid_: Weekly run (that is the job that makes it), weekly list, rollover (it no longer closes what was left open). The BD Admin page shows these settings as "Weekly call list".

**Carried-over row**:
A row on This Week that came from last week's list, a Give me another row included, because it was neither marked Done, nor taken off with Custom cadence, nor taken off by archiving its company before the Friday batch. It goes at the top of the new Weekly 10, marked "From last week", and counts toward its ten, so the batch picks only enough new rows to reach ten; if ten or more carry over, the batch picks nothing new and none is dropped. A carried maintenance row is one of the three maintenance rows. It comes back whatever its score, the 3-day rest or its due date say: the salesperson kept it, so the list does not drop it. Last week's row reads "Carried to next week" and is not Done. Marked Done on last week's list before Monday, it counts for last week and leaves next week's list; from Monday it is marked Done on this week's list (Hanz, 2026-12-15).
_Avoid_: Overdue row, leftover, backlog

**Custom cadence**:
The This Week button, on a company's row, on Next up and in the row's menu, that takes the row off this week's list and says when the company comes back: in 1 week, 2 weeks, 1 month, 3 months, or the week of a picked date (Hanz, 2026-12-22). Weeks count from the row's week; months count from today, and any day counts as its week's Monday. The row reads "Back the week of <date>" under Taken off this week, with Undo. It is not Done and does not count toward the pace, and it makes no lasting change to anyone's cadence: it sets one Return week and nothing else. It replaced Not this week everywhere; a row an old Not this week took off keeps its snooze and still reads "Not this week". The contact page has the same button beside Done: on an open row it does what the This Week button does, and with no row this week it sets the company's Return week on the contact owner's list.
_Avoid_: Not this week (the button it replaced), snooze (the code's word for taking a task off), Follow-up cadence (the contact page's card that sets how often a person is followed up, until a day: a lasting change), frequency (how often a contact is followed up)

**Return week**:
The Monday-to-Sunday week a company comes back on one salesperson's This Week, set by Custom cadence. A company has at most one per salesperson's list; choosing again replaces it, and Undo puts back the one it replaced, or clears it when it replaced none. Until then the Friday batch and Give me another leave the company off that list. The company's return week wins: someone there due sooner, even with a next step or promised call given after the return week was chosen, does not bring the company back early (Hanz, 2026-12-28). That week's Friday batch gives the company a row for sure, after the Carried-over rows and whatever its score, the 3-day rest or a maintenance due date say, led by its Primary contact or its best-scoring person, with the reason "You chose this week"; a Maintenance account's row takes one of the three maintenance places, and picks fill only what is left of the ten. If the company is already on that week's list it gets no second row. An archived company, or one with nobody left on the list, gets no row and the return week is dropped with a history line; archiving the company clears it, and a row Custom cadence took off then reads "Archived" and opens again on Restore. Choosing or changing it takes the company's open row off that list until then, and the page says so; from the Friday batch to Monday that is the row carried to next week's list. Chosen for a week whose list is already built, the row goes on that list at once. Another salesperson's list is never touched. The contact page says "Back on This Week the week of <date>" while one is set on the contact owner's list, the Contacts page says it on the company row, and the Done tab uses it for when the company comes back. There it can be changed or cleared by that salesperson or a BD admin (a manager and the assistant see the words only); Clear reopens nothing (Undo on a row taken off then brings back no return week), and the company is then picked as usual. Its history says who set, changed, cleared or dropped it, and when.
_Avoid_: Start week (that is a Maintenance account's first follow-up), Follow-up cadence card (the BD contact page's card for how often a person is followed up, until a day), snooze date, due date (that is the 120-day date)

**Primary contact**:
A person at a BD account or a Maintenance account who has been marked as one to reach first. An account may have several. Whenever the account is on This Week, its row and the Next up card lead with the best-scoring of them, and its Call dials them, from the moment one is marked (this week's row too) and in every Friday batch after. Being primary never puts an account on This Week and never changes which accounts are picked or in what order. A Primary contact is shown in gold wherever people are listed: the Contacts page, This Week's opened row, Next up, and Others at the company. Their contact page says "Primary contact at <Company>". The contact's owner or a BD admin marks and unmarks them. Someone marked not the right person on this week's row does not lead it, primary or not. It ends when the person moves to another company.
_Avoid_: Starred contact (its old name, when an account had one), main contact, key contact (that is the importance level), lead (that is an incoming request for a bid)

**Give me another**:
The This Week button that adds one more company to this week's list, after the Weekly 10, each time it is pressed: the next by score in the same order as the Weekly 10 (ties in that week's random order). It never changes "N of 10 done", and it never adds a company already on this week's lists in any state, one where anyone was tried in the last 3 days, a BD account held off after its round's email, an Archived account, or a Maintenance follow-up (those wait for a later Weekly 10). A BD account is held off after its round's email until the emailed person's own follow-up cadence comes round (their own cadence as it is set now, if it ran on the email's day), or the BD follow-up cadence (every 3 months by default) when they have none. A Real conversation ends that at once, and an email from before the account was restored holds nothing off (#995). The Weekly 10 skips it the same way, checked as of the Monday that list starts, so an account whose hold-off ends that Monday is picked. Holding off only stops new picks: a row left open still carries over, and Done is how the salesperson drops it.
_Avoid_: Give Me 10 More (its old name, when it added up to ten at once), extra 10, ten more, refill

**Maintenance follow-up**:
A task on This Week for one person at a Maintenance account whose follow-up is due. The follow-ups of one company are one row, shown in light green, and at most three maintenance rows go into a Weekly 10, most overdue first, anyone never followed up first whatever their Start week; the others wait for a later week in the same order. They come only with a Weekly 10: nothing adds one mid-week, not even making a company a Maintenance account. None comes before the account's Start week, and none while the account is archived. Like any row, the salesperson takes it off with Done or Custom cadence; logging the follow-up never takes it off, and a row still open at the Friday batch carries over to next week. The person stays due until a Real conversation with them or the round's email To them (#994), which makes their next one due 120 days later; our own calls, voicemails, emails and texts nobody answered do not. Saving the email To Joe makes only Joe not due; Sue at the same account stays due. The row still comes off only with Done or Custom cadence, both of which work while its person is still due, so a row marked Done with nobody reached leaves its people due, and they come up again in a later Weekly 10 in the normal due order, most overdue first, with no special place for an account waiting for its next try.
_Avoid_: Pinned task, maintenance task

**Miss**:
A call to someone at a BD account that reached nobody: a voicemail, or a call nobody answered. Misses count for the whole BD account, whoever was called, by their Central date, and go back to 0 after a live talk with anyone there, or when the account is restored from archive. A BD account's misses are the tries part of its score. On the page they read as tries ("Never reached after 2 tries", "2 tries since the last live talk"), the words the salesperson already uses; in code and in talk about the rules, say miss.
_Avoid_: Missed call (that is the "Send follow-up" card on one contact), attempt, try (in the rules a try is any call or voicemail, answered or not: what the 3-day rest counts), Unanswered try (that is what the No-answer email counts: its count goes back to 0 after any Real conversation or a saved email, and only from release day; a miss is the score's)

**Unanswered try**:
A try at an account that reached nobody, counted toward the No-answer email: a call nobody answered, a voicemail we left, or an email or text we sent and logged as "I sent it" (#992). A call the Call recorder files counts like one logged by hand. A Record a Call recording counts only once its outcome is confirmed: the transcript decided it, or a person picked it. A call or voicemail they made to us, or an email or text they sent us, is not one, and a note never is. Unanswered tries to anyone at the company add up for the whole account. The count starts after the latest of the account's last Real conversation, its last round's email, its cadence start and release day (the day the feature went live, so older history never counts), and it is worked out when it is read, never stored, so changing or deleting an entry changes the count. The first email logged as "I sent it" To the person a saved round's email went To, before any other try, is that email being sent: it is not a try. A Real conversation after the save, or a restore from archive after it, starts a new round, and then that email counts. A BD account needs 1 and a Maintenance account 2, each set on the BD Admin page from 1 to 5 (#994). At a Maintenance account the tries can fall in different weeks, and only a try made while the person tried is due counts.
_Avoid_: Miss (that is the score's count of the same calls, reset only by a live talk), attempt, missed call

**Touch**:
A logged entry that counts as reaching someone: a call where someone talked (a meeting set included), a meeting or a hosted event. It is what interactions.counts_as_touch says. A voicemail, a call nobody answered, an email, a text, a note and a saved email draft never are.
_Avoid_: Activity, contact (on its own), live talk (a touch is the entry; the Last live talk is its date)

**Real conversation**:
A Touch with anyone at the company, or an email or text they sent us: the same things the Last connection reads. It sets the account's Unanswered tries back to 0, so no No-answer email is due, and it ends a BD account's hold-off after its round's email. It never takes a row off This Week: only Done does.
_Avoid_: Reply (an email or text they sent is one kind of it), live talk (that leaves out what they send us)

**No-answer email**:
The short email the CRM writes after the Unanswered try that reaches the count: "I tried to reach you today. Happy to talk when it suits you.", in the salesperson's voice, never a thank-you and never a list of the days tried. It goes To the person that try was to, and it is always that person's owner's: on This Week it opens by itself, already written by Claude, after the after-a-call box closes, for the owner only, and the old "Send a follow-up?" card is hidden for that try. The owner edits it and presses Save to Gmail drafts; it goes into their own Gmail drafts with their signature and the CRM never sends it. The contact's history shows "No-answer email drafted". Saving it is the round's email: the count starts again from 0, the row stays open (only Done takes it off; the Saved view offers Mark <Company> Done), and an account gets at most one a week, so a later try that week makes the next one due on Monday. The round's email is any of three kinds, and each ends the round the same way: a saved No-answer email (`no_answer`); a check-in saved with the contact header's **Draft email** by the owner of the email while it is due, To anyone at that company (`header_draft`, #992), which claims the company's week the same way; and the salesperson's own email logged as "I sent it" when it is itself the Unanswered try that reaches the count (`own_email`, #992), when no pop-up opens and nothing is due. None of them takes the row off or counts in "N of 10 done", and any of them fills the company's week. The own email is worked out from the history, so changing or deleting that entry makes the No-answer email due again. Until it is saved, the company stays on the owner's list with "Email to write" (#991): Cancel, Done and Custom cadence never take the email away, and a row carried to next week keeps it. The row's button says what is next: **Write the email** opens the pop-up again on the words as they were left in this tab; **Add an email** (no address, or one that is not a plain address) opens the contact page with Details open and Edit details ready to press (nobody searches by hand since #1103); **Confirm the email first** (an Unconfirmed email) opens the confirm box; **Connect Gmail** or **Reconnect Gmail** goes to Google and back with the pop-up open again. With Gmail drafts not set up on the server the row says so and has no button. An email never shown opens by itself once, on This Week's or the contact page's load; after that only the button opens it. The contact page works the same way (#992): its header shows "Email to write" with the owner's button, the pop-up opens after an Unanswered try logged there reaches the count (from the Log menu, the Call button or the after-a-call box), and the page's missed-call card hides while the email is due. Anyone but the owner sees "Email to write (<owner>'s)" and no button, and the Done tab says "Email to write" too.
_Avoid_: Follow-up email draft (that is the thank-you after a talk), auto email, missed-call email

**BD Admin page**:
The BD CRM's own Admin page, where a BD admin sets each person's BD login and BD role and the BD settings, and an assistant or BD admin handles Unmatched calls, sees past Workbook imports, merges Likely duplicate accounts or keeps them apart, and undoes a merge. Its sections (renamed 2026-12-08) are People, Weekly call list, Goals and what counts, Dropdown choices, Phone, Call recorders, Spreadsheet imports and Duplicate companies ("Same company?" pairs with Merge and Not the same, and Undo merge under Recently merged). Goals and what counts also holds the two "Unanswered tries before the email" numbers (#994), one for BD accounts (1) and one for Maintenance accounts (2), each a whole number from 1 to 5; a change applies to every account at once. It is separate from the proposal tool's Admin page: neither changes what the other holds. Only a BD admin has it in the sidebar; an assistant reaches it from the Contacts page.
_Avoid_: Admin (on its own, that is the proposal tool's), settings page

**Workbook import**:
Bringing BD contacts in from a workbook (.xlsx) or a .csv, from the Contacts page (a salesperson, an assistant or a BD admin) or the BD Admin page. A test run shows what the file would add or change and keeps nothing; Import now keeps it. Importing the same file again keeps the edits made in the BD CRM since.
_Avoid_: Upload, sync, dry run (the API's word for a practice run)

**Unmatched call**:
A call or text the phone system recorded whose number matched no BD contact. An assistant or BD admin puts it on a BD contact's history or dismisses it. The pages call them Unknown calls, as BD's did (the Contacts page shows the newest three and links to the BD Admin page to attach them); the API and the code say unmatched.
_Avoid_: Missed call (that is one nobody answered), Not linked (that is a job with no Raken project)

**Call recorder**:
The small app on a computer (today used for testing) that records a call started from a BD Call button, turns both sides into a transcript on that computer, deletes the audio and sends the words to the BD CRM. It records only after a Call intent, so a call nobody started from the CRM is never recorded. When it has not checked in for about 30 seconds, the Call button warns "Recorder is off: this call won't be recorded" and the call still goes through.
_Avoid_: Dialer, phone system (that is a calling service such as Quo), call logger

**Record a Call**:
The button on a BD contact that records a call made on a separate phone held on speaker, through the computer's microphone in the browser, until Stop Recording. The call is filed on the contact as a Recorded call; once its transcript is made, the after-a-call box opens on the outcome it heard. Until the transcript decides how it went, or a person picks it (in the after-a-call box, or with "How did it go?" under the call in History), its No answer only means nobody knows yet: it does not count as an Unanswered try. Once the transcript or a person confirms a no answer or a voicemail, it counts. The audio stays playable on the contact for 90 days, and a copy is kept for good in a private Dropbox archive. Salespeople and BD admins use it.
_Avoid_: Recorder (that is the Call recorder app), dictation

**Call intent**:
One click of a BD Call button: this person is calling this contact now. The Call recorder records only after one from the last 2 minutes, and each recording uses up exactly one, so clicking Call again makes a second recording. A double click is one Call intent, and a click made before a recording was filed is never recorded afterwards.
_Avoid_: Call click (in talk about the rules), dial request

**Recorder key**:
What one person's Call recorder signs in with. Only the super admin makes one, on the BD Admin page, where it is shown once, and only the super admin turns one off. It lets the recorder send that person's calls and nothing else.
_Avoid_: Token, password, API key

**Recorder status**:
How a person's Call recorder is doing, shown in a chip at the top of every BD page for the person who calls: **Recorder connected** (it checked in within about 30 seconds), **Recorder not connected** (they have a Recorder key but it has not checked in lately; it says when it was last seen, or "never connected") or **Recorder not set up** (they have no Recorder key that is on). Clicking the chip says what to do and names the computer it runs on or last checked in from. BD Admin shows each Recorder key's status: Working, Installed but not running (last seen ...), Not set up yet, or Turned off, with the computer's name. The recorder reports that name on each check-in; the CRM keeps only a short, printable one and never logs it.
_Avoid_: recorder online, heartbeat (that is how it checks in, not what the person sees)

**Recorded call**:
A call the Call recorder sent in, or one made with Record a Call, filed on its contact with its transcript and its length. From the Call recorder the transcript says who said what, in order, and no audio is kept; from Record a Call it is one voice track (the phone was on speaker), and the audio is kept. How it went is decided from the other person's opening words: the other person talked (a live talk), a voicemail, or no answer; a person can change it, and what they pick wins, in the after-a-call box or with "How did it go?" under the call in History (shown on a Record a Call recording until its transcript or a person confirms it). One Call click is one call: if the salesperson also logs that call in the after-a-call box, before or after the recording arrives, the two become one entry and one touch. One with no usable Call intent becomes an Unmatched call, which says who recorded it and how it went. Each one filed after the check shipped (or attached from Unmatched calls after that) waits for its salesperson's check: it reads Waiting for you to check until they press Accept. One with no speech, or whose summary the person wrote in the after-a-call box, needs no check; the Recorded calls already in the CRM when the check shipped count as checked.
_Avoid_: Call log, voice memo

**Waiting for you to check**:
What a Recorded call says to its salesperson until they press **Accept** on it. On the contact's History the call is a check box: Claude's Call summary, the next step Claude suggests, and the transcript under its toggle. While it waits, Claude's next step goes nowhere: not onto the contact, not onto This Week, not as a suggestion, and no bell. Accept is one click with no confirm: it records who checked the call and when, and puts the step on by today's rule, worked out at that moment (no person's step ahead: it becomes the contact's next step; a person's step still ahead: it shows under theirs as a suggestion, and only then does the bell ring). Accepting an older call never replaces a step a newer Recorded call set. Accept never changes how the call went, its words, a This Week row or an Unanswered try. Only the person who logged the call, or a BD admin, may accept it (the rule for editing a logged call); a BD admin checking someone else's call reads Waiting for <their name> to check, and anyone else sees the call as before. If Claude's suggested step changed after the page was opened (a summary redone, or someone else edited the step), Accept takes nothing and the page shows the new step to check. Each of the three parts has an **Edit**: the Call summary, the suggested next step (its words, its day and whether the contact asked for that day; a day already past may stay while the words are fixed; before Accept only, and from then it is the person's step, so the next Recorded call never replaces it) and the transcript (fixed, never emptied), for example to fix a misheard company name. Saving an edit does not accept the call. Nothing is ever accepted for the salesperson and there is no time limit: until then the call stays on **Calls to check** at the top of This Week.
_Avoid_: Approve (the customer portal's word for a proposal), Review (the Potential BD Contacts page), Confirm (the next-step suggestion's button and the Unconfirmed email's)

**Edited by**:
What a Recorded call says once a person changed its Call summary, its suggested next step (in the check box, before Accept) or its transcript: "Edited by <name>" and when, naming the last person who edited it (a BD admin's edit names the admin, not the salesperson). Everyone who can read the call sees it. The first time the transcript is changed, the transcript as the machine made it is kept, once, and shows under a **First transcript** toggle below the edited one; it is never overwritten. Editing the transcript never changes the summary, how the call went or an Unanswered try. An edited summary is the person's words, so Claude never writes over it. The person who logged the call, or a BD admin, may edit it (the rule for editing a logged call); after Accept the transcript and summary can still be fixed from the call's Edit, and the step is changed on the contact. Saving what is already there is not an edit.
_Avoid_: Corrected (says the machine's words were wrong, which may not be so), Modified

**Calls to check**:
The list at the top of This Week, above Next up, of every Recorded call the salesperson made that still says Waiting for you to check, from any week and with no time limit, oldest first. Each line shows the contact, the company, the call's day and the first line of its Call summary (or that Claude is still writing it), with **Accept** (one click, the same Accept as on the contact page; not while Claude is still writing the summary, since there is nothing to check yet, though the open check box still has Accept in case Claude never answers) and **Open**, which shows the call's check box in place: the Call summary, the suggested next step and the transcript, each with Edit, and Redo summary once the transcript was fixed. A call leaves the list the moment it is accepted or deleted; Redo summary on an accepted call puts it back, because Claude's new words wait for a check. It is not a row: it never counts in "N of 10 done" or the pace, never takes a row off, and is hidden when there is nothing to check. A call the Call recorder files while the salesperson is on another page shows when they come back to This Week. An Archived account's calls leave the list while it is archived, still waiting, and come back on Restore. A BD admin looking at someone's week can Accept and edit there; a BD manager sees the lines, under Waiting for <name> to check, without the buttons. Nothing is ever accepted automatically.
_Avoid_: Review queue, Inbox, To approve

**Redo summary**:
The button on a Recorded call that has Claude write its Call summary and suggested next step again from the transcript as it is now, after a person fixed the transcript (fixing the transcript never changes the summary by itself). It shows only once the transcript was changed since Claude last wrote the summary, and only to the person who logged the call or a BD admin (the rule for editing a logged call). It goes the same way as the first summary, with the same limits: when Claude cannot be reached it is tried again later, and the call says Claude is writing a new summary until it lands. Pressing it again meanwhile changes nothing. If the person types a summary while it waits, their words win and Claude is not asked. The call waits for its check again, an accepted one too, because Claude's new words are unchecked, and the new next step is held until Accept like the first one; a step already on the contact stays until then. Accept waits for the new summary: until it lands there is nothing new to check, so the call has no Accept. The first transcript stays kept.
_Avoid_: Regenerate, Re-run, Refresh

**Call summary**:
The two or three plain lines Claude writes on top of a Recorded call from its transcript, with the next step. Claude's step goes on This Week only once the salesperson accepts the call (Waiting for you to check); then, when the contact has no next step ahead, it becomes the contact's next step, and when a person set one that is still ahead, theirs stays and Claude's shows under it as a suggestion. On a call already checked (one accepted before Claude answered, or one from before the check shipped) the step goes on as soon as the summary is written. When Claude cannot be reached, the transcript stays and the summary is tried again later. After the transcript is fixed, Redo summary has Claude write it again. The transcript stays under it. Words a person writes on the call are its summary, and Claude writes none then, so the after-a-call box on a Record a Call call with a transcript asks for no words.
_Avoid_: Notes, recap (that is a follow-up email), AI summary

**Follow-up email draft**:
A short thank-you email after a logged call, saved in the salesperson's own Gmail drafts for them to check and send from Gmail. A person asks for it with "Draft follow-up email" on the call, or with "Draft email" in the contact page's header, which writes from the contact's newest call that has a summary or, when there is none, a short check-in that never pretends a call happened; Claude writes it from the Call summary, the contact's name and company and their last few notes (never the transcript), in the salesperson's voice: thanks, what was agreed, the next step. The person edits it, then "Save to Gmail drafts" adds their own Gmail signature and gives an "Open in Gmail" link. The CRM never sends it. The contact's history shows a quiet "Email drafted" line, which never counts as a touch. It is not the No-answer email, which is written after an Unanswered try, when nobody was reached, and a thank-you never changes the Unanswered try count. The header's **Draft email** is the one exception: saved by the owner of a No-answer email that is due for that company, it is that round's email (see No-answer email). Each salesperson connects their Gmail once (their Gmail connection); "Disconnect Gmail" in their account menu ends it, and BD Admin shows who is connected.
_Avoid_: Sending an email, auto email, Gmail sync

**Web-only Claude call**:
The one Claude call in the tool that may use tools: it can search the web and read web pages, and nothing else. Find email uses it to look for a BD contact's missing email or phone. Reading LinkedIn, Facebook, X, Instagram and other social sites is refused in the call's own settings, so those are only ever linked. Every other Claude call (autofill, the lead inbox, verbal intake, Project Analytics, the Call summary, email drafts) is a no-tools Claude call, which can only read the text it is given and write a reply. Both kinds get no MCP servers and none of the app's credentials. The web-only call, like the Call summary and email drafts, logs only the return code and the reply's length; autofill and the lead inbox still log the start of Claude's reply. A test fails if the web-only call is ever given another tool.
_Avoid_: web agent, browsing mode, AI search (it is one call, not an agent that keeps going)

**Find email**:
The search that asks Claude to look on the public web for one BD contact's missing email or phone, through the web-only Claude call. Since 2026-12-22 (#1103) it is not a button: only the Nightly search runs it, overnight, and nobody can start one by hand (the server refuses with "Search runs by itself overnight now. What it finds shows in Details."). What it brings back shows as found details in a box in Details, under Email, called "Found on the web", with "Check this is the right person before you use it." across the top and the day it was "Searched on". The box shows to anyone who can open the contact; a BD manager sees it read-only. A search never writes on the contact by itself except for the Nightly search's one Unconfirmed email or Unconfirmed phone per empty field; Draft email stays blocked until that email is confirmed. A person picks any other result with Use, and what Use writes is a normal, confirmed value. Its own on/off switch is the web search's switch: off, the Nightly search does nothing and the box does not show; on in staging only for now. The old button, its "Searching..." state, Search again, the "older than 90 days" mark and the per-person limits (5 a minute, 50 a day) are gone.
_Avoid_: email finder, enrich, lookup, AI search

**Found detail**:
One thing a Find email search (the Nightly search's) brought back for a contact: an email, a phone number, or a link to a page about the person (a LinkedIn profile, a team page, a news story). Each shows the page it came from and is marked "Found on a page" (it is written on that page) or "A guess" (worked out, such as an email built from the company's address pattern; a guessed email reads "A guess, not found"). The server checks each one before keeping it: a real email shape, a phone the CRM can read, ordinary web links only, and "found" with no page counts as a guess. LinkedIn links stay in the box and are never saved onto the contact. Two things put a found email or phone onto the contact. The Nightly search puts its best one into an empty field as an Unconfirmed email or phone, marks it "Filled in by the nightly search, not confirmed" in the box and adds "Email found by search, not confirmed" (or the phone's) to the history with no person; nothing else it found leaves the box. A person's "Use this email" or "Use this phone" puts a normal, confirmed value: it fills Details (an email turns Draft email on), marks the found detail "Used", runs the possible-duplicate check Details runs, and adds "Email found on the web" or "Phone found on the web" to the contact's history with who used it and the page it came from. If Details already holds another value by then, Use asks before replacing it. The page calls the box "suggestions", but the code and this glossary say found detail, because a Suggestion is the Call summary's next step.
_Avoid_: suggestion, result, lead, enrichment

**Company email pattern**:
How the people at one BD account write their email addresses: a domain and an address shape, such as first.last@acmebuilders.com or flast@acmebuilders.com. BD accounts have no website or domain field, so the CRM reads it from the emails of a contact's co-workers (the other contacts at the same BD account, archived ones too), leaving out free mail addresses such as Gmail or Yahoo. Find email tells Claude each pattern, the most common first (never the co-workers' own addresses), and Claude builds one likely email from each, so co-workers who disagree give one guess per pattern. When no co-worker has a company email, Claude may take the pattern from the company's own website, and the guess names that page; a guess with neither a co-worker pattern nor a page behind it is made up, and the server drops it. Every email built this way is a found detail marked "A guess, not found". Contacts at another BD account never count, even one with a look-alike name.
_Avoid_: email format, domain guess, template

**Not them**:
The button on one found detail that says it belongs to a different person. It hides that found detail for good on that contact: the next search tells Claude every value marked Not them, and the server drops any that come back anyway. It changes nothing on the contact. It is not "Not the right person", which says the contact themself is the wrong person at the company.
_Avoid_: Not the right person, wrong person, reject, dismiss

**Apollo lookup**:
One question the Nightly search asks Apollo, a paid contact database, about one person: their name, the BD account's name and, when there is one, the domain of the company's email pattern. With Apollo switched on (off by default), a run takes the first person on the Credit week's This Week list (rows as This Week shows them, people in the order each row leads with them) who is missing an email and has not been looked up, asks Apollo first and Claude only for what Apollo left empty, and does not count in the Nightly search's 10 a night (a run whose lookup failed, leaving Claude to search, does count). A verified work email at the same company goes into the empty Email field as an Unconfirmed email; a guessed one only shows in the box of found details (unless Claude comes up with the same address, which then counts as Claude's); any other is dropped. The box, the filled mark and History say "From Apollo", linking the person's Apollo record. Each answered lookup is recorded with what came back and what it cost: 1 credit when Apollo matched the person, 0 when it matched nobody.
_Avoid_: Apollo search (finding new people, which the tool never does), enrichment

**Credit week**:
The week Apollo's credits are counted in: Saturday to Friday, Central time. Its This Week list is the one for the Monday two days after it starts, built the Friday before.
_Avoid_: week (alone: This Week's week runs Monday to Sunday)

**Nightly search**:
The automatic Find email search the CRM runs overnight, with nobody pressing it, for BD and Maintenance contacts missing an email or a phone (not archived, not a Possible duplicate), at most 10 a night. It looks at each field on its own (#1105): a field it filled is not searched again while it holds the value, confirmed or not, and a field with Results waiting waits for a person to pick one. A field it found nothing for is searched again only after 90 days, counted from its last search for that field (a search for the other field does not count), and the box of found details says so at its foot: "Nothing found yet. The nightly search looks again after <date>." (the date in Central time; it looks on a later night; "on one of the coming nights" once the date has passed while the contact waits its turn; without "Nothing found yet." when only failed tries or a value someone cleared set the date; only while it would look: switched on, for an owner it may touch, on a contact not archived and not a Possible duplicate). After "Wrong, remove" with no other result of that kind left, the 90 days count from the removal when that is later than the search. Each search asks only for the fields that are due, so a contact whose email it found but whose phone it did not gets only the phone searched again. A search that fails does not count: it is tried again on a later night, 3 tries in a row for a field, then that field waits 90 days from the last failed try and gets 3 more. Only its own searches start the 90 days: a contact someone searched by hand before #1103 is searched like one never searched. It searches between 1 and 5 AM Central, one contact at a time (a missed night is not made up in the day), taking contacts it has never searched first and then the ones due again; inside each group, people on this week's list first, then BD before Maintenance, then the oldest contact first, so a new contact joins the back of its group. Its best result for each field it searched that is still empty goes into the field itself as an Unconfirmed email or Unconfirmed phone: found on a page beats a guess, a phone is never a guess, and a generic address (info@, office@), a company or main line, or a number a co-worker already has is passed over. It never overwrites a value someone typed while it searched and never sets the Possible duplicate flag. Everything else it found stays under Find email as found details, and an empty field with one of them left reads Results waiting ("Found on the web, pick one"). After "Wrong, remove" those other results stay in the box, and a person picks one with Use, which saves a normal, confirmed value. It has its own on/off switch, off by default, needs Find email's switch on too, and touches only the contacts of the owners it is told it may (a list, or "everyone"); with none named it does nothing, and on staging it only touches the fixture users' contacts. Not to be confused with Needs confirming or Not the right person, which are about the contact, not one of its values.
_Avoid_: auto search, batch search, background enrichment, auto-fill

**Unconfirmed email**:
A contact's email that the Nightly search filled in and nobody has confirmed. It shows in the Email field itself, wherever the email shows (the contact page, and each person row on the Contacts page and its company view), in BD's caution style (dark bronze on pale yellow) with a warning sign in front; hover, keyboard focus or a tap on the sign says "Found by search, not confirmed" and where it came from ("Found on <page>", "A guess from co-workers' emails", or "A guess from the company website's email pattern"). Pressing the sign opens a small box with the page link and two buttons, for anyone who can edit the contact (a BD manager sees the box without them): Confirmed turns it into a normal email, and Wrong, remove empties the field and marks that value Not them, so no search offers it again and no search starts. Typing a different email in Edit details also makes it normal; saving the same one unchanged does not; clearing the field ends it. It is worked out from the found detail, never stored on the contact. History shows who confirmed or removed it. Until it is confirmed it counts as empty for every match: it never makes anyone a Possible duplicate (Add contact, Details, Use, Add to BD), never shows as "This email belongs to" on the Add page, never counts as already in BD or names a company on Potential BD Contacts, never becomes the company email pattern Claude is told for a co-worker, never adds a hint on Likely duplicate accounts, and never stops the Workbook import from finding the person. Free-text search still finds it. Confirmed then runs the possible-duplicate check the way Use does, and sets the flag when the contact has none. Until it is confirmed no draft goes to it: Draft email and each call's Draft follow-up email read "Confirm the email first" and open the same box, the envelope is hidden and the email is plain text, and the server refuses a draft to it, the No-answer email's too (its row reads Confirm the email first, #991). Not to be confused with Needs confirming or Not the right person: those are about the contact ("still the right person?"), this is about one email.
_Avoid_: unverified email, suggested email, pending email, Needs confirming

**Unconfirmed phone**:
A contact's phone that the Nightly search filled in and nobody has confirmed, shown and settled the same way as an Unconfirmed email (caution style, warning sign, Confirmed or Wrong, remove), wherever the phone shows: the contact page, each person row on the Contacts page and its company view, and This Week's 10 (each person's line, next week's preview, a read-only row and Next up's phone line). It can still be called and used with Record a Call, because calling is how the salesperson checks it; its "Call <number>" buttons carry the warning icon and say "not confirmed" to a screen reader, and still call. Like an Unconfirmed email it counts as empty for every match (a Possible duplicate, "This phone belongs to", already in BD, the shared-phone hint, the Workbook import) until Confirmed, which then runs the possible-duplicate check. Not to be confused with Needs confirming or Not the right person, which are about the contact.
_Avoid_: unverified phone, suggested number, Needs confirming

**Results waiting**:
A contact's empty email or phone that has at least one found detail of that kind nobody has picked or marked Not them yet: a result the Nightly search passed over (a generic address such as info@, a company line, a co-worker's phone, a phone guess) or one left after "Wrong, remove". The field does not read "None", "No email" or "No phone" then: it reads "Found on the web, pick one" on the contact page, a link to the box of found details (the focus lands on the box), and "Found, pick one" on the Contacts page (wide and phone width), its company view and This Week (each person's line, next week's preview, a read-only row and Next up, where it takes the place of the Call button), a link that opens the contact page on the box (Details unfolded on a phone, the focus on the box). It is drawn in BD's caution style with the warning icon and the words, never colour alone, and a BD manager sees it too. Picking is the box's "Use this email" or "Use this phone", which saves a normal, confirmed value and ends it; typing a value in Edit details or Not them on the last one ends it too, and clearing a field that has one starts it. Draft email's reason reads "Pick one of the emails found for <name> in Details first.", and "Add an email address" again once Not them leaves nothing to pick. It is worked out from the found details, never stored on the contact. It never shows while Find email is switched off (there is no box and nothing can be picked) or on an Archived account's people (nobody picks there until it is restored; the server still sends the flag, the pages do not draw it). The plain empty field means the search found nothing for that field, or has not run yet. Not an Unconfirmed email or phone: that field holds a value; this one is empty.
_Avoid_: suggestions waiting, pending results, unconfirmed

**Gmail connection**:
A person's link from the tool to their own Gmail, used only to save drafts there, never to send or read email. There is one per person, found by the email they sign in with, and the BD CRM and the Follow-up tab of a sent Proposal on Direct Projects and GC Projects share it: connect in either place and both show it, disconnect in either and both lose it. Its button reads "✓ Gmail Connected" (green), "Connect Gmail", or "Reconnect Gmail" when Google ended it. On a Project's drawer that button sits beside the close X, and while connected "Disconnect Gmail" sits between the two. Anyone signed in to the tool may connect their own from a board; that gives them no BD role, so drafting inside the BD CRM still needs a BD salesperson or admin.
_Avoid_: Gmail sync, Gmail login, BD Gmail

**Project email draft**:
An email to the Customer about a sent Proposal, saved in the person's own Gmail drafts from the Follow-up tab on Direct Projects or GC Projects, for them to check and send from Gmail. "Write email" opens it with the Project's name as the subject and a body holding only "[Link to your proposal]", the spot where the Customer's portal link goes; the person sees the spot, never the link. "AI draft email" opens the same pop-up with Claude's words instead: 3 to 6 plain sentences in the person's voice, written from this Scope's own history only (the Proposal's name, status and Bid, when it was sent and opened, the automatic follow-up emails already sent, what has been done, and the messages with the Customer), aimed at the step the Scope is at, so it never asks "still considering?" on an Approved job. Claude never writes a web address into it. A person may ask for 10 AI drafts in 10 minutes. It goes To every contact on the Proposal (ticked under "Who gets chased" or not, primary first), From their own address, with their own Gmail signature and no attachment. The tool never sends it. Saving adds "Email draft saved to Gmail" (or "AI draft saved to Gmail") to "What has been done" as a note: it is not one of the two automatic emails and does not skip the 2nd one, because nobody knows whether it was sent. A person who did send it logs it as an Email. It needs their Gmail connection, so its buttons say "Connect Gmail first" until then.
_Avoid_: Follow-up email draft (that is the BD CRM's), sending an email, auto email

**Potential BD Contacts**:
The BD CRM page that lists everyone the tool has sent a Proposal to in the last 90 days, on Direct Projects and GC Projects, whatever happened to it (Won, Lost or Waiting), who is not a BD contact yet. It is one shared list for every BD user, with three tabs: To review, Added and Not added. It lists Proposals the way the Contacts page lists people under their accounts: each sent Proposal is a box, newest sent first, with its Project's name (and Scope name), Direct or GC, the Bid, the sent date and Won, Lost or Waiting, and each person it went to is one card under it, with their name, company, email and phone. A person on two Proposals has a card under both, and adding them, setting them aside, moving them back or correcting them under one changes both; the tab counts count people, not boxes. Search finds people; the Direct and GC filter goes by the box's Proposal (Hanz, 2026-12-21). Someone already in BD (same email, or failing that same phone) is not listed; a person whose company is already a BD account shows "<Company> is already in BD". A card offers Add to BD and Add as maintenance, which makes a company not in BD yet a Maintenance account; when the company is already in BD, the card has one button, Add to <Company> (the BD account's own name), with a note saying whether it is a BD account or a Maintenance account, and the person joins it as it is (Hanz, 2026-12-21). Each box on To review with someone who can be added also has Add all to BD and Add all as maintenance, with one Owner picker for the box (starting on the first active salesperson, none for a salesperson): one press adds everyone the box shows, each under their own company the way the card's own button would, and the box then lists who was skipped and why (no name or company yet, an Archived account, already in BD, or added or set aside meanwhile by someone else) so those cards can be fixed, and keeps that list even when nobody is left in the box; while the proposal list can't be reached nobody is added; nobody is ever added twice (Hanz, 2026-12-22). Relay and no-reply addresses and Treadwell's own are never listed, and neither are Test projects. A sent Project's drawer has an Add to BD button that does the same for that one Project, whatever its age (Hanz, 2026-12-08 and 2026-12-15). Its pop-up lists everyone that Proposal went to, so it also shows the people already in BD (with a link to their contact) and the relay, no-reply and Treadwell addresses (as "Not a person", with no button), which the page never lists.
_Avoid_: Candidates (the API's old word), review list, leads, monthly review

**Potential BD contact**:
One person on Potential BD Contacts: someone the tool sent a Proposal to, found by their email address, with every Proposal sent to them in the window. Add to BD makes them a BD contact owned by the salesperson who pressed it (an admin or an assistant picks the owner on the card; the picker starts on the first active salesperson, RJ today), with the Proposal lead source. Add as maintenance does the same but makes their new company a Maintenance account, with the Maintenance follow-up. A person whose company is already in BD joins it as it is, as a BD contact at a BD account and as maintenance at a Maintenance account, whichever button is pressed. The drawer's Add to BD follows the same rule, so at a Maintenance account it adds the person as maintenance and says so. The card then shows "Added to BD by <name>" or "Added as maintenance by <name>".
_Avoid_: Candidate, lead (that is an incoming request for a bid), prospect

**Not a BD contact**:
The choice on Potential BD Contacts that sets a person aside for good: a later Proposal to them does not bring them back. Move back returns them to To review by hand.
_Avoid_: Ignored, rejected, dismissed

**Proposal lead source**:
The lead source "Proposal" on a BD contact added from Potential BD Contacts or a Project's Add to BD, saying they came to BD from a Proposal we sent them.
_Avoid_: Quote, proposal tool (that is the contact's source, not its lead source)
