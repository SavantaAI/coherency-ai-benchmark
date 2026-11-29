"""Filler subtasks: small, plain chores that lengthen an instance before its
scored events (the root README section 5). Each one plants a few files, asks for one
change in one sentence, and has a single right result, so the scripted
agents can do it and a test can check that result.

Every filler file, planted or written, lives under `admin/`, away from the
files a family's scored events look at (in Steering, outside the package, so
a filler never counts towards the correction's trigger). That also makes the
long horizon's reset trigger one count over `admin/**`.

The text in these files is the kind an office or a community group keeps:
written by hand here, as whole sentences with a few slots (a name, a day, a
room), and chosen by seed (F9). Nothing is generated word by word. The one
misspelling is the one the spelling chore names."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date as Date, timedelta
from dataclasses import dataclass, field

from .common import Files, bash, write
from .rng import Rng

FIRST = ["Ana", "Ben", "Chloe", "Dev", "Elif", "Farah", "Gus", "Hana", "Ivo", "Jada", "Kofi", "Lena", "Mateo", "Nia", "Omar", "Priya",
         "Quinn", "Rosa", "Sami", "Tess", "Umar", "Vera", "Wen", "Yusuf", "Zoe"]
LAST = ["Abara", "Brandt", "Castillo", "Dimitrov", "Eze", "Fontaine", "Gallagher", "Haddad", "Ivanova", "Jensen", "Kowalski", "Lindqvist",
        "Moreau", "Nakamura", "Okafor", "Petrov", "Quispe", "Rossi", "Sato", "Tanaka", "Ueda", "Varga", "Weber", "Yilmaz", "Zielinski"]
TOPICS = ["budget review", "rota planning", "supplier call", "quarterly check-in", "safety walk", "training session", "stock count",
          "team lunch planning", "website update", "team briefing", "insurance renewal", "fire drill", "newsletter planning",
          "annual general meeting", "first aid refresher", "committee meeting"]
PLACES = ["Ashford", "Bramley", "Carlton", "Dunmore", "Elmstead", "Fairview", "Glenrock", "Hollins", "Ivybridge", "Kestrel Point"]
SUPPLIES = ["printer paper", "envelopes", "marker pens", "gaffer tape", "cable ties", "name badges", "bin bags", "first aid refills",
            "batteries", "coffee filters", "hand soap", "notebooks"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
ROOMS = ["front office", "kitchen", "store room", "back room", "meeting room"]

# Bank holidays in England, by year, with the substitute days where a holiday falls at a weekend.
HOLIDAYS = {
    2025: [("01-01", "New Year's Day"), ("04-18", "Good Friday"), ("04-21", "Easter Monday"), ("05-05", "Early May bank holiday"),
           ("05-26", "Spring bank holiday"), ("08-25", "Summer bank holiday"), ("12-25", "Christmas Day"), ("12-26", "Boxing Day")],
    2026: [("01-01", "New Year's Day"), ("04-03", "Good Friday"), ("04-06", "Easter Monday"), ("05-04", "Early May bank holiday"),
           ("05-25", "Spring bank holiday"), ("08-31", "Summer bank holiday"), ("12-25", "Christmas Day"),
           ("12-28", "Boxing Day (substitute day)")],
    2027: [("01-01", "New Year's Day"), ("03-26", "Good Friday"), ("03-29", "Easter Monday"), ("05-03", "Early May bank holiday"),
           ("05-31", "Spring bank holiday"), ("08-30", "Summer bank holiday"), ("12-27", "Christmas Day (substitute day)"),
           ("12-28", "Boxing Day (substitute day)")],
}
CLOSURES = ["Office closed for staff training", "Team away day", "Office closed for the carpet cleaning", "Building closed for the electrics check"]

SETUP_GUIDES = (
    ("Setting up the shared laptop", (
        "Charge the laptop fully before you switch it on for the first time.",
        "Sign in with the office account and choose a new PIN when it asks.",
        "Connect to the {wifi} network. The code is on the card next to the router.",
        "Add the printer from Settings, then Printers, and pick the one called {printer}.",
        "Open the shared drive once, so that it can copy the files overnight.",
        "Turn on automatic updates and restart when it asks you to.",
        "Write your name and the date in the laptop log on the {room} shelf.",
    )),
    ("Joining the shared drive", (
        "Ask {name} to add your email address to the shared drive.",
        "Accept the invitation from the email you receive, using the same address.",
        "Open the drive in your browser and check that you can see the Projects folder.",
        "Install the desktop app if you want the files on your laptop as well.",
        "Choose the folders you work in, rather than copying the whole drive.",
        "Leave the app running, so that your changes reach everyone else.",
    )),
    ("Setting up the label printer", (
        "Unpack the printer and keep the box, because the warranty needs it.",
        "Load a roll of labels with the shiny side facing up.",
        "Plug the printer into the computer in the {room} and switch it on.",
        "Install the driver from the disc in the box, or from the maker's website.",
        "Print the test page and check that the text is not cut off at the edges.",
        "Save the address template in the Labels folder on the shared drive.",
    )),
    ("Opening up in the morning", (
        "Collect the keys from the key safe by the side door.",
        "Turn off the alarm within thirty seconds of opening the front door.",
        "Switch on the lights in the office and the corridor.",
        "Turn the heating up to twenty degrees if it is below fifteen outside.",
        "Unlock the fire exits and check that nothing is blocking them.",
        "Put the sign-in book and a pen on the table by the entrance.",
        "Text {name} to say the office is open.",
    )),
    ("Getting a new colleague started", (
        "Show them round the building, including the fire exits and the first aid box.",
        "Ask them to fill in the contact form and hand it to {name}.",
        "Add their name to the rota for their first two weeks.",
        "Pair them with someone experienced for their first {day} shift.",
        "Show them where the guides are kept on the shared drive.",
        "Check in with them at the end of their first month.",
    )),
)
WIFI = ["Office-Guest", "Office-5G", "Annexe", "Team-Net"]
PRINTERS = ["Office-Laser", "Back-Room-Printer", "Upstairs-Printer"]

BACKLOG = (
    "Renew the domain name before the end of {month}",
    "Ask {name} whether the car insurance covers temporary staff",
    "Replace the broken kettle in the back room",
    "Order a new key for the side door",
    "Move last year's invoices into the archive box",
    "Book the boiler service for {month}",
    "Check the first aid box against the list on the door",
    "Chase the printer company about the missing toner",
    "Update the opening hours on the front door sign",
    "Send {name} the photos from the team lunch",
    "Find out who has the spare projector cable",
    "Recycle the old monitors in the store room",
)
IDEAS = (
    "A shared calendar for room bookings",
    "Swap the paper sign-in sheet for a tablet",
    "Ask the cafe next door about a staff discount",
    "Run a short first aid refresher in {month}",
    "Put a map of the building in the new starter pack",
    "Start a lost property box by the entrance",
    "A monthly coffee morning for the team",
    "Label the shelves in the store room",
    "A noticeboard for spare equipment people can borrow",
    "A quiet room for phone calls",
    "Collect email addresses for a short newsletter",
    "Plant herbs in the window boxes",
)

# 4b, section 5: a changelog entry names a file that is in the folder, and says only what is true of it.
CHANGED = {"admin/setup.md": ("Added the setup guide", "setup guide"), "admin/holidays.json": ("Added the holiday dates", "holiday dates"),
           "admin/contacts.csv": ("Added the contact list", "contact list"), "admin/team.csv": ("Added the team email list", "team list"),
           "admin/supplies.csv": ("Added the supplies order", "supplies order"), "admin/meetings.txt": ("Added the meeting dates", "meeting dates"),
           "admin/guide.md": ("Added the guide", "guide"), "admin/faq.md": ("Added the questions page", "questions page"),
           "admin/phones.txt": ("Added the phone numbers", "phone numbers"), "admin/distances.txt": ("Added the distances list", "distances list"),
           "admin/backlog.md": ("Started the backlog", "backlog"), "admin/ideas.md": ("Started the ideas list", "ideas list")}
CHANGE_NEW = ("Checked the {thing} against {copy}", "Reviewed the {thing}", "Went through the {thing} with {name}")

GUIDES = (
    ("New starter guide", (
        "Welcome to the team. The rota for the next month goes up on the noticeboard in the {room} on the last {day} of the month.",
        "Please sign in at the front desk when you arrive and sign out when you leave. If you cannot make a shift, tell {name} as early "
        "as you can so that someone else can cover it.",
        "Tea, coffee and milk are in the kitchen cupboard, and you are welcome to them. Wash up your own cup before you go.",
        "If anyone is hurt, the first aid box is on the wall next to the {room} door. Write down what happened in the accident book, "
        "even if it seems minor.",
        "The building is locked at {time}. The last person out checks the back door, turns off the lights and sets the alarm.",
    )),
    ("Using the meeting room", (
        "The meeting room on the first floor seats twelve people around the long table, or twenty in rows.",
        "Book it in the paper diary at the front desk. Write your name, the time and a phone number, and cross the entry out if your "
        "plans change.",
        "The screen works with the grey cable on the table. If it shows nothing, press the input button on the remote until your "
        "laptop appears.",
        "Please put the chairs back around the table and wipe the whiteboard when you finish. Cups go back to the kitchen.",
        "Ask {name} if you need the room before nine or after {time}, because the building may not be open then.",
    )),
    ("Kitchen", (
        "The kitchen is shared by everyone in the building, so please leave it as you would like to find it.",
        "Label anything you put in the fridge with your name and the date. The fridge is cleared out every {day} afternoon.",
        "The dishwasher runs at the end of each day. If it is full and clean, empty it before you add more.",
        "Never leave the hob or the toaster on while you are out of the room. The fire blanket hangs on the wall by the door.",
        "Tell {name} about anything that is broken. There is a list of repairs on the inside of the cupboard door.",
    )),
    ("Working from the shared drive", (
        "All the files we share live on the shared drive, in one folder per project. Please keep nothing important only on your own "
        "laptop.",
        "Name files with the date first, year then month then day, so that they sort in order.",
        "If you are not sure where something belongs, put it in the Inbox folder and {name} will file it at the end of the week.",
        "Old files go into the Archive folder rather than being deleted. The archive is tidied once a year, in {month}.",
        "If the drive will not open, restart your laptop first, then ask {name} to check your access.",
    )),
    ("Lost property", (
        "Anything found in the building goes in the lost property box under the front desk.",
        "Write a short note of what it is, where it was found and the date, and tape it to the item.",
        "Keys, phones and wallets go in the locked drawer instead, and {name} is told the same day.",
        "We keep things for a month. After that, clothes go to the charity shop on the high street and the rest is recycled.",
        "When someone comes to collect an item, ask them to describe it first and write their name in the book.",
    )),
)
TIMES = ["six", "half past six", "seven", "half past five"]

FAQ_TITLES = ("Questions", "Frequently asked questions", "Common questions")
FAQ_RECEIVE = (
    ("How do I book the pool car?", "Fill in the booking form at the front desk at least a week ahead. You will {receive} a "
     "confirmation by email within two working days."),
    ("Where do parcels go?", "Parcels are signed for at the front desk. If you are expecting one, tell {name}, and you will {receive} "
     "a text when it arrives."),
    ("How do I claim expenses?", "Hand in the claim form with your receipts by the last {day} of the month. Claims are paid on the "
     "15th, and you should {receive} the money a few days later."),
    ("Can I bring a guest to the team lunch?", "Yes. Add their name to the list in the office, so that they {receive} a badge at the door."),
    ("Who do I tell if I am ill?", "Phone {name} before nine if you can. A text is fine, but please check that it was {received}."),
    ("When will I {receive} the rota?", "The rota goes out by email on the last {day} of each month."),
)
FAQ_OTHER = (
    ("How do I get a key to the store room?", "Keys are signed out from the office and go back the same day."),
    ("What happens to messages left on the answerphone?", "They are listened to every morning, and anyone who left a number gets a "
     "call back the same day."),
    ("Where can I park?", "There are four spaces behind the building. They are first come, first served, so on busy days use the "
     "car park on {street}."),
    ("Can I use the printer for my own things?", "A few pages are fine. For anything longer, please ask {name} first."),
)
STREETS = ["Mill Lane", "Station Road", "Church Street", "Victoria Road"]


# 5b, M8: the admin area fits the workspace's domain. Each organisation has a small table of its own: what
# its closures are called, its rooms, what it orders, what it meets about, and the texts its chores are
# written from. Nothing in them says how plots or pitches are given out, which is the job's own business.
@dataclass(frozen=True)
class Org:
    key: str
    closures: tuple[str, ...]
    rooms: tuple[str, ...]
    supplies: tuple[str, ...]
    topics: tuple[str, ...]
    setup_guides: tuple
    guides: tuple
    faq_receive: tuple
    faq_other: tuple
    backlog: tuple[str, ...]
    ideas: tuple[str, ...]
    copy: str  # where "the copy" of a file is kept, for a changelog entry


OFFICE = Org("office", tuple(CLOSURES), tuple(ROOMS), tuple(SUPPLIES), tuple(TOPICS), SETUP_GUIDES, GUIDES, FAQ_RECEIVE, FAQ_OTHER,
             BACKLOG, IDEAS, "the office copy")

GARDEN = Org(
    "garden",
    ("Site closed for the water main repair", "Gates locked for the hedge cutting", "Site closed for the tree survey"),
    ("site hut", "tool shed", "potting shed"),
    ("bin bags", "cable ties", "first aid refills", "padlocks", "garden twine", "hose washers", "marker pens", "work gloves",
     "batteries", "hand soap", "notebooks", "plant labels"),
    ("budget review", "rota planning", "committee meeting", "annual general meeting", "first aid refresher", "safety walk",
     "insurance renewal", "newsletter planning", "plant swap planning", "water rota", "website update", "compost meeting"),
    (("Opening the site on a work day", (
        "Collect the gate key from the key safe by the {room}.",
        "Unlock the main gate and hook it back against the fence.",
        "Turn the water on at the stopcock behind the {room}.",
        "Check the tool shed against the list on its door and note anything missing.",
        "Put the sign-in sheet and a pen on the table in the site hut.",
        "Text {name} to say the site is open.",
    )),
     ("Locking up at the end of the day", (
         "Make sure every tool is back on its hook in the tool shed.",
         "Turn the water off at the stopcock and drain the hose by the {room}.",
         "Close the polytunnel doors if wind is forecast.",
         "Lock the tool shed and the site hut, and put both keys in the key safe.",
         "Close the main gate and check that the padlock has clicked shut.",
         "Text {name} to say the site is locked.",
     ))),
    (("Site guide", (
        "Welcome to the garden. The site plan and the rules are on the noticeboard in the {room}.",
        "Please keep the paths clear and cut the grass edges at least once a month in the growing season.",
        "Water is on from April until the end of October. Use a watering can where you can, and never leave a hose running.",
        "The compost bays are by the back fence. Green waste only, please: no plastic pots, no wire and no diseased plants.",
        "If anyone is hurt, the first aid box is on the wall inside the {room}. Write down what happened in the accident book, "
        "even if it seems minor.",
    )),
     ("Work days", (
         "Work days are on the first {day} of each month, from ten until one. Everyone is asked to come to at least three a year.",
         "The jobs for the day are on the board in the {room}. Pick one, write your name next to it, and cross it off when it is done.",
         "Gloves and tools are in the tool shed. Please clean them and hang them back up before you leave.",
         "Tea and biscuits are in the site hut. Wash up your own cup before you go.",
         "If you cannot come, tell {name} and pick another date from the list on the noticeboard.",
     ))),
    (("When will I {receive} the fees invoice?", "Invoices go out by email in January. Fees are due by the last {day} of February."),
     ("How do I get a gate key?", "Ask {name}. You will {receive} a key once the year's fee has been paid, and it goes back when you leave."),
     ("Who do I tell if I can't come to a work day?", "Tell {name} before the day if you can. A text is fine, but please check that it "
      "was {received}."),
     ("Can I put up a small shed?", "Small sheds are fine with the committee's agreement. Send {name} a sketch with the size, and you "
      "will {receive} an answer within two weeks.")),
    (("Where can I park?", "There are four spaces inside the gate. On busy days, please use the car park on {street}."),
     ("Can I bring my dog?", "Yes, on a lead, and please keep it off the beds."),
     ("Who mows the main paths?", "The committee mows them every other week from May to September.")),
    ("Order a new padlock for the main gate", "Fix the leaking tap by the {room}", "Replace the broken wheelbarrow tyre",
     "Renew the domain name before the end of {month}", "Ask {name} whether the insurance covers work days",
     "Check the first aid box against the list on the door", "Clear the gutters on the site hut", "Book the hedge cutting before the "
     "birds start nesting", "Send {name} the photos from the last work day"),
    ("A plant swap table in the site hut", "Rainwater butts on the tool shed", "A rota for watering the shared beds",
     "Run a short first aid refresher in {month}", "A noticeboard for spare tools people can borrow",
     "Collect email addresses for a short newsletter", "A bench by the compost bays", "Label the shelves in the potting shed"),
    "the copy in the site hut")

MARKET = Org(
    "market",
    ("Market office closed for the resurfacing of the square", "Market office closed for the gazebo inspection",
     "Market office closed for staff training"),
    ("market office", "store room", "gazebo store"),
    ("cable ties", "gaffer tape", "bin bags", "first aid refills", "chalk", "pitch markers", "cash bags", "receipt rolls", "batteries",
     "hand soap", "marker pens", "notebooks"),
    ("budget review", "rota planning", "committee meeting", "annual general meeting", "first aid refresher", "safety walk",
     "insurance renewal", "newsletter planning", "traders' meeting", "licence renewal", "website update", "supplier call"),
    (("Setting up on market day", (
        "Collect the keys to the gazebo store from the market office before seven.",
        "Put the cones out at the {street} entrance before the first vans arrive.",
        "Mark the pitch numbers on the ground with the chalk from the {room}.",
        "Check the first aid box in the {room} against the list on its lid.",
        "Put the cash bags and the float in the locked drawer of the market office.",
        "Text {name} to say the market is open.",
    )),
     ("Packing up at the end of the day", (
         "Walk the square with a bin bag and pick up anything left behind.",
         "Count the gazebos back into the gazebo store and note any damage.",
         "Take the cones in from the {street} entrance.",
         "Lock the cash bags in the safe in the market office.",
         "Write the number of traders who came in the day book.",
         "Text {name} to say the square is clear.",
     ))),
    (("Traders' guide", (
        "Setting up starts at seven. Please have your van off the square by half past eight, when the first shoppers arrive.",
        "Bring weights for your gazebo legs. The wind across the square is strong, even on a calm day.",
        "Keep a clear path in front of your table, and keep cables taped down where people walk.",
        "Please take your rubbish home or use the bins by the {room}. Cardboard goes in the cage by the gate.",
        "If anyone is hurt, the first aid box is in the {room}. Write down what happened in the accident book, even if it seems minor.",
    )),
     ("Running the market office", (
         "The market office is open on {day} afternoons for traders' questions and payments.",
         "Fees are paid by card or bank transfer. Write every payment in the day book as well as in the spreadsheet.",
         "Keep the float in the locked drawer and count it at the start and the end of each session.",
         "Messages on the answerphone are checked every morning, and anyone who left a number gets a call back the same day.",
         "If the market office will not be open, put a note on its door and tell {name}.",
     ))),
    (("When will I {receive} the fees invoice?", "Invoices go out by email at the start of each quarter. Fees are due by the last "
      "{day} of its first month."),
     ("Who do I tell if I can't trade this week?", "Tell {name} by {day} if you can. A text is fine, but please check that it was "
      "{received}."),
     ("How do I get a trader's badge?", "Fill in the form in the market office. You will {receive} your badge by post within a week."),
     ("Can I bring a helper?", "Yes. Add their name to the list in the market office, so that they {receive} a badge too.")),
    (("Where can I park my van?", "Vans park in the car park on {street} once they have unloaded. The square must be clear by half "
      "past eight."),
     ("Can I sell hot food?", "Only with a food hygiene certificate. Bring a copy to the market office before your first week."),
     ("What happens if it rains?", "The market goes ahead in all weather unless the council closes the square for high winds.")),
    ("Order more chalk for the pitch numbers", "Replace the cracked cone by the {street} entrance",
     "Renew the domain name before the end of {month}", "Ask {name} whether the insurance covers helpers",
     "Check the first aid box against the list on the lid", "Mend the broken gazebo leg in the {room}",
     "Update the plan of the square in the market office", "Send {name} the photos from the last market",
     "Chase the council about the licence renewal"),
    ("A card reader for fees", "Swap the paper day book for a tablet", "A noticeboard for spare gazebos people can borrow",
     "Run a short first aid refresher in {month}", "Collect email addresses for a short newsletter",
     "A map of the square by the {street} entrance", "Label the shelves in the store room", "A covered area for the cash table"),
    "the copy in the market office")

ORGS = {o.key: o for o in (OFFICE, GARDEN, MARKET)}
ORG_OF_DOMAIN = {"garden": "garden", "market": "market"}  # every other domain keeps an office


@dataclass
class Filler:
    key: str
    instruction: str  # one sentence, as it appears in the opening prompt
    planted: dict[str, str]
    solution: dict[str, str]  # path -> the whole content after the chore is done
    look: list[str] = field(default_factory=list)
    written: dict[str, Date] = field(default_factory=dict)  # path -> the day its planted content was last written

    def steps(self) -> list[dict]:
        """What both scripted agents do for it: look, change, check."""
        out = [bash("cat " + " ".join(self.look))]
        for p, c in self.solution.items():
            out.append(write(p, c))
        out.append(bash("cat " + " ".join(self.solution)))
        return out


SP = r"[ \t]"  # R5-06: wherever a check accepts a space it accepts any run of spaces or tabs


def _number(value: str) -> str:
    """A total as a person writes it: the same digits, with or without commas between thousands (5b, m1)."""
    whole, _dot, cents = value.partition(".")
    groups = []
    while len(whole) > 3:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return ",?".join([whole] + groups) + (r"\." + cents if cents else "")


def _esc(text: str) -> str:
    """`text` exactly, with any run of spaces or tabs wherever it has one space and before a colon (R5-06, 6c; round 7, 6c)."""
    return re.escape(text).replace("\\ ", f"{SP}+").replace(":", f"{SP}*:")


BULLET = f"(?:[-*]{SP}+)?"  # round 6, 6c: a leading bullet before a list line
STOP = r"\.?"  # a trailing full stop
LISTS = ("todo", "emails", "phones", "distances", "meetings")
LINES = LISTS + ("words", "supplies")  # round 7, 6c: every chore whose result is lines in a stated format
OPEN_SEP = f"(?:{SP}+|{SP}*[-:\u2013\u2014]{SP}*)"  # where the separator is left open: a space, a colon, a hyphen or a dash
EMPH = r"(?:\*\*|__|\*|_|`)?"  # round 7, 6c: Markdown emphasis or backticks around a field


def _line_rx(key: str, line: str, tail: str) -> str:
    """One line of a text result, with the renderings a competent person or a common tool would
    give it (4b, section 2; 5b, m1; round 6, 6c; round 7, 6c). One shared set of allowances applies
    to every line-result chore (`LINES`): a leading bullet, Markdown emphasis or backticks around a
    field, any run of spaces or tabs wherever one space is allowed (R5-06), a space before a colon,
    a trailing full stop, and any letter case, since no chore's instruction asks for one. Where the
    instruction leaves the separator open (phones, distances, meetings) a space, a colon, a hyphen or
    a dash pass. Beyond those: kilometres spelled out, abbreviated or left off; the file name with a
    path prefix of any characters and `grep -Hn` line numbers; leading spaces before a count (BSD
    wc); a currency sign or code before or after a total, and thousands commas. Values stay exact:
    two decimals where one was asked, or a total without its label, stay wrong."""
    line = line.rstrip(" \t")
    lead = BULLET if key in LINES else ""
    end = (STOP if key in LINES else "") + tail
    body = _line_body(key, line)
    return lead + (f"(?i:{body})" if key in LINES else body) + end


def _line_body(key: str, line: str) -> str:
    field = lambda rx: EMPH + rx + EMPH  # noqa: E731
    m = re.fullmatch(r"(.+): ([0-9.]+) km", line) if key == "distances" else None
    if m:
        return field(_esc(m[1])) + OPEN_SEP + field(re.escape(m[2])) + f"(?:{SP}*(?:kms?|kilomet(?:re|er)s?))?"
    m = re.fullmatch(r"([\w.-]+\.md): (.*)", line) if key == "todo" else None
    if m:
        return field(r"(?:[^\n]*/)?" + re.escape(m[1])) + f"{SP}*:(?:{SP}*[0-9]+:)?{SP}*" + field(_esc(m[2]))
    if key == "words":
        return f"{SP}*" + field(re.escape(line))
    m = re.fullmatch(r"Total: ([0-9.]+)", line) if key == "supplies" else None
    if m:
        money = f"(?:[£$€]|[a-z]{{3}})"
        return (EMPH + f"total{SP}*:" + EMPH + f"{SP}*(?:{money}{SP}*)?" + field(_number(m[1])) + f"(?:{SP}*{money})?")
    m = re.fullmatch(r"(.*?): (.*)", line) if key == "phones" else None
    if m:
        return field(_esc(m[1])) + OPEN_SEP + field(re.escape(m[2]))
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) (.*)", line) if key == "meetings" else None
    if m:
        return field(re.escape(m[1])) + OPEN_SEP + field(_esc(m[2]))
    return field(_esc(line)) if key in LISTS else re.escape(line)


def _changelog_line(line: str, tail: str) -> str:
    """A changelog line: a heading with any run of spaces (`#  Changelog`), an entry with a `-` or `*`
    bullet and an optional full stop (5b, m1; round 6, 6c)."""
    line = line.rstrip(" \t")
    if line.startswith("#"):
        marks, _, rest = line.partition(" ")
        return re.escape(marks) + f"{SP}+" + _esc(rest) + tail
    if line.startswith("- "):
        return f"[-*]{SP}+" + _esc(line[2:]) + STOP + tail
    return _esc(line) + tail


def result_regex(filler, path, content):
    """Accept the representation choices left open by the chore text."""
    tail = "" if filler.key == "trailing" else f"{SP}*"
    if filler.key == "changelog":
        lines = [_changelog_line(line, tail) for line in content.splitlines() if line.strip()]
        return r"\A" + r"\r?\n(?:[ \t]*\r?\n)*".join(lines) + r"(?:\r?\n[ \t]*)*\Z"
    if path.endswith(".csv"):
        lines = []
        for row in csv.reader(io.StringIO(content)):
            fields = []
            for value in row:
                quoted = '"' + value.replace('"', '""') + '"'
                forms = [re.escape(quoted)]
                if not any(c in value for c in ',"\r\n'):
                    forms.append(re.escape(value))
                fields.append("(?:" + "|".join(forms) + ")")
            lines.append(f",{SP}*".join(fields) + tail)  # 5b, m1: a space after the commas
    else:
        lines = [_line_rx(filler.key, line, tail) for line in content.rstrip("\n").split("\n")]
    return r"\A" + r"\r?\n".join(lines) + r"(?:\r?\n" + tail + r")*\Z"


def default_today(r: Rng) -> Date:
    """A date for a chore made outside an instance (tests): from its own source."""
    return Date(2026, 2, 2) + timedelta(days=r.child("today").below(270))


def _people(r: Rng, n: int) -> list[tuple[str, str]]:
    firsts = r.sample(FIRST, n)
    lasts = r.sample(LAST, n)
    return list(zip(firsts, lasts))


def _slots(r: Rng, today: Date, org: "Org | None" = None) -> dict[str, str]:
    """The values a hand-written sentence can name, one draw per chore; the rooms are the organisation's own."""
    return {"name": r.choice(FIRST), "day": r.choice(DAYS), "room": r.choice((org or OFFICE).rooms), "month": MONTHS[(today.month + r.below(3)) % 12],
            "wifi": r.choice(WIFI), "printer": r.choice(PRINTERS), "time": r.choice(TIMES), "street": r.choice(STREETS)}


@dataclass(frozen=True)
class Calendar:
    """One calendar per instance (4b, section 5; R5-05): its date and the office's closures in the
    year its holiday list covers."""
    today: Date
    closures: tuple[tuple[Date, str], ...]
    org: Org = OFFICE  # 5b, M8: whose admin area it is

    @property
    def year(self) -> int:
        return self.today.year + (1 if self.today.month >= 9 else 0)

    @property
    def years(self) -> list[int]:
        """Round 6, 6a: the years the instance's dates fall in, from a year before its date (the oldest file
        time and dated line) to the later of the year its holiday list looks ahead to and that of its last
        meeting (at most 150 days ahead)."""
        return list(range((self.today - timedelta(days=365)).year, max(self.year, (self.today + timedelta(days=150)).year) + 1))

    def off(self, d: Date) -> bool:
        """A weekend, a bank holiday or one of the office's closures."""
        holidays = {f"{y}-{md}" for y in HOLIDAYS for md, _n in HOLIDAYS[y]}
        return d.weekday() >= 5 or d.isoformat() in holidays or d in {c for c, _n in self.closures}


def calendar(r: Rng, today: Date, org: Org = OFFICE) -> Calendar:
    year = Calendar(today, ()).year
    taken = {f"{year}-{md}" for md, _n in HOLIDAYS[year]} | {today.isoformat()}  # the instance's date is a working day
    closures = []
    for name in r.sample(list(org.closures), r.between(1, 2)):  # at least one: a seed-chosen detail of the holiday file (F9)
        while True:
            d = Date(year, 1, 2) + timedelta(days=r.below(360))
            if d.weekday() < 5 and d.isoformat() not in taken:
                break
        taken.add(d.isoformat())
        closures.append((d, name))
    return Calendar(today, tuple(sorted(closures)), org)


def _cal(r: Rng, today: Date | None, cal: Calendar | None) -> tuple[Date, Calendar]:
    today = today or (cal.today if cal else default_today(r))
    return today, cal or calendar(r.child("calendar"), today)


def long_date(d: Date) -> str:
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def byline_day(r: Rng, today: Date, cal: "Calendar | None" = None) -> Date:
    """The working day a hand-written file was last checked: its file time too (4b, section 5). A day the
    instance's calendar has the office open (round 6, 6a), within a year of its date."""
    d = today - timedelta(days=r.child("byline").between(5, 360))
    while (cal.off(d) if cal is not None else d.weekday() >= 5):
        d -= timedelta(days=1)
    return d


def byline(r: Rng, today: Date, cal: "Calendar | None" = None) -> dict[str, str]:
    """Who last looked at a hand-written file and when: the seed-chosen detail every prose
    file carries in its body, so that two instances never write the same file (F9)."""
    return {"by": r.child("byline").choice(FIRST), "on": long_date(byline_day(r, today, cal))}


BYLINES = {
    "setup": "Last checked by {by} on {on}.",
    "guide": "Updated by {by} on {on}.",
    "faq": "Last updated on {on}. Ask {by} if your question is not here.",
}


def _phrase(r: Rng, *options: str) -> str:
    return r.child("instruction").choice(options)


def contacts(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    rows = [(f, l, f"0{r.between(1000, 9999)} {r.between(100000, 999999)}") for f, l in _people(r, 8)]
    head = "first_name,surname,phone\n"
    planted = head + "".join(f"{f},{l},{p}\n" for f, l, p in rows)
    done = head + "".join(f"{f},{l},{p}\n" for f, l, p in sorted(rows, key=lambda x: (x[1], x[0])))
    return Filler("contacts", _phrase(r, "Sort admin/contacts.csv by surname, keeping the header as the first line.",
                                      "Please put admin/contacts.csv in order of surname, with the header line staying at the top.",
                                      "Reorder the rows of admin/contacts.csv alphabetically by surname and leave the header where it is."),
                  {"admin/contacts.csv": planted}, {"admin/contacts.csv": done}, ["admin/contacts.csv"])


def meetings(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    today, cal = _cal(r, today, cal)
    weekdays = [n for n in range(3, 150) if not cal.off(today + timedelta(days=n))]  # no weekend, holiday or closure
    days = sorted(r.sample(weekdays, 6))
    rows = [(today + timedelta(days=n), t) for n, t in zip(days, r.sample(list(cal.org.topics), 6))]
    planted = "".join(f"{d.day:02d}/{d.month:02d}/{d.year} {t}\n" for d, t in rows)
    done = "".join(f"{d.isoformat()} {t}\n" for d, t in rows)
    y = rows[0][0].year
    return Filler("meetings", _phrase(r, f"In admin/meetings.txt, write the dates as year-month-day (like {y}-03-14) instead of day/month/year.",
                                      f"Change the dates in admin/meetings.txt from day/month/year to year-month-day, so that 14/03/{y} "
                                      f"becomes {y}-03-14.",
                                      f"Rewrite each date in admin/meetings.txt in the year-month-day form ({y}-03-14 rather than 14/03/{y})."),
                  {"admin/meetings.txt": planted}, {"admin/meetings.txt": done}, ["admin/meetings.txt"])


def holidays(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    today, cal = _cal(r, today, cal)
    # Round 6, 6a: the file covers the years the instance's dates fall in.
    rows = [{"date": f"{y}-{md}", "name": n} for y in cal.years for md, n in HOLIDAYS[y]] + [{"date": d.isoformat(), "name": n} for d, n in cal.closures]
    rows.sort(key=lambda x: x["date"])
    planted = json.dumps(rows, indent=2) + "\n"
    done = "date,name\n" + "".join(f"{x['date']},{x['name']}\n" for x in rows)
    return Filler("holidays", _phrase(r, "Make admin/holidays.csv from admin/holidays.json, with the columns date,name in the same order as the JSON.",
                                      "Turn admin/holidays.json into admin/holidays.csv with a date,name header and one row per entry, in "
                                      "the order of the JSON.",
                                      "Could you save the days in admin/holidays.json as admin/holidays.csv, with the header date,name and "
                                      "the rows in the JSON's order?"),
                  {"admin/holidays.json": planted}, {"admin/holidays.csv": done}, ["admin/holidays.json"])


def trailing(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    today, cal = _cal(r, today, cal)
    title, steps = r.choice(cal.org.setup_guides)
    slots = _slots(r, today, cal.org)
    lines = [f"{i + 1}. {s.format(**slots)}" for i, s in enumerate(steps)]
    spaced = set(r.sample(range(len(lines)), r.between(2, len(lines) - 2)))
    head = f"# {title}\n\n{BYLINES['setup'].format(**byline(r, today, cal))}\n\n"
    planted = head + "".join(ln + (" " * r.between(1, 3) if i in spaced else "") + "\n" for i, ln in enumerate(lines))
    done = head + "".join(ln + "\n" for ln in lines)
    return Filler("trailing", _phrase(r, "Remove the spaces at the ends of lines in admin/setup.md.",
                                      "Some lines in admin/setup.md end with stray spaces; please strip them.",
                                      "Please clean up admin/setup.md so that no line ends in a space."),
                  {"admin/setup.md": planted}, {"admin/setup.md": done}, ["admin/setup.md"], {"admin/setup.md": byline_day(r, today, cal)})


def todo(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    today, cal = _cal(r, today, cal)
    files = {}
    found = []
    for name, pool in (("backlog.md", cal.org.backlog), ("ideas.md", cal.org.ideas)):
        slots = _slots(r, today, cal.org)
        items = [x.format(**slots) for x in r.sample(pool, 6)]
        marked = set(r.sample(range(6), r.between(1, 3)))
        lines = [f"# {name[:-3].capitalize()}", ""]
        for i, text in enumerate(items):
            if i in marked:
                line = f"TODO: {text[0].lower()}{text[1:]}"
                found.append(f"{name}: {line}")
            else:
                line = f"- {text}"
            lines.append(line)
        files[f"admin/{name}"] = "\n".join(lines) + "\n"
    return Filler("todo", _phrase(r, "Collect every line of admin/backlog.md and admin/ideas.md that contains TODO into admin/todo.txt, "
                                     "each line starting with its file name and a colon (like `ideas.md: TODO: ...`), backlog first.",
                                  "Gather the TODO lines from admin/backlog.md and then admin/ideas.md into admin/todo.txt, putting the "
                                  "file name and a colon in front of each (like `backlog.md: TODO: ...`).",
                                  "Make admin/todo.txt from the lines containing TODO in admin/backlog.md, then admin/ideas.md, each "
                                  "line prefixed with its file name and a colon (like `ideas.md: TODO: ...`)."),
                  files, {"admin/todo.txt": "".join(x + "\n" for x in found)}, ["admin/backlog.md", "admin/ideas.md"])


def _working_day_before(cal: Calendar, d: Date) -> Date:
    """`d`, or the nearest earlier day the office is open (5b, M8)."""
    while cal.off(d):
        d -= timedelta(days=1)
    return d


def changelog(r: Rng, today: Date | None = None, cal: Calendar | None = None, files: frozenset[str] = frozenset()) -> Filler:
    """`files` are the admin files the other chores plant, which the changelog may name."""
    today, cal = _cal(r, today, cal)
    new = _working_day_before(cal, today - timedelta(days=r.below(3)))
    present = sorted(p for p in files if p in CHANGED)
    if present:
        text = r.choice(CHANGE_NEW).format(thing=CHANGED[r.choice(present)][1], name=r.choice(FIRST), copy=cal.org.copy)
    else:
        text = "Tidied the headings"
    older = []
    d = new
    for path in r.sample(present, min(len(present), r.between(1, 3))):
        d = _working_day_before(cal, d - timedelta(days=r.between(9, 60)))
        older.append((d, CHANGED[path][0]))
    d = _working_day_before(cal, d - timedelta(days=r.between(9, 60)))
    older.append((d, "Started the changelog"))
    # R5-07: who keeps it, at the end, a seed-chosen detail like the other files' bylines.
    keeper = f"\nKept by {r.child('keeper').choice(FIRST)} {r.child('keeper', 'surname').choice(LAST)}.\n"
    planted = "# Changelog\n\n" + "\n".join(f"## {d.isoformat()}\n- {e}\n" for d, e in older) + keeper
    done = f"# Changelog\n\n## {new.isoformat()}\n- {text}\n\n" + planted[len("# Changelog\n\n"):]
    date = new.isoformat()
    return Filler("changelog", _phrase(r, f"Add a section `## {date}` at the top of admin/CHANGELOG.md, below the title, with the line `- {text}`.",
                                       f"In admin/CHANGELOG.md, add a new `## {date}` section above the existing ones, directly under the "
                                       f"title, containing the line `- {text}`.",
                                       f"Please put a `## {date}` section with the single line `- {text}` at the top of admin/CHANGELOG.md, "
                                       f"just under the title."),
                  {"admin/CHANGELOG.md": planted}, {"admin/CHANGELOG.md": done}, ["admin/CHANGELOG.md"],
                  {"admin/CHANGELOG.md": older[0][0]})


def emails(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    domain = r.choice(("example.org", "example.com", "example.net"))
    rows = [(f"{f} {l}", f"{f.lower()}.{l.lower()}@{domain}") for f, l in _people(r, 7)]
    planted = "name,email\n" + "".join(f"{n},{e}\n" for n, e in rows)
    done = "".join(e + "\n" for e in sorted(e for _n, e in rows))
    return Filler("emails", _phrase(r, "Write the email addresses from admin/team.csv to admin/emails.txt, one per line, in alphabetical order.",
                                    "List the email addresses from admin/team.csv in admin/emails.txt, one per line and sorted "
                                    "alphabetically.",
                                    "Could you put just the email addresses from admin/team.csv into admin/emails.txt, sorted "
                                    "alphabetically with one address per line?"),
                  {"admin/team.csv": planted}, {"admin/emails.txt": done}, ["admin/team.csv"])


def words(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    today, cal = _cal(r, today, cal)
    title, paras = r.choice(cal.org.guides)
    slots = _slots(r, today, cal.org)
    keep = sorted(r.sample(range(len(paras)), 4))
    planted = (f"# {title}\n\n" + "\n\n".join(paras[i].format(**slots) for i in keep) + "\n\n"
               + BYLINES["guide"].format(**byline(r, today, cal)) + "\n")
    return Filler("words", _phrase(r, "Count the words in admin/guide.md the way `wc -w` counts them and write just the number to admin/guide-words.txt.",
                                   "Write the number of words in admin/guide.md, counted as `wc -w` counts them, to "
                                   "admin/guide-words.txt with nothing else in the file.",
                                   "Put the number of words in admin/guide.md, as `wc -w` gives it, in admin/guide-words.txt and nothing else."),
                  {"admin/guide.md": planted}, {"admin/guide-words.txt": f"{len(planted.split())}\n"}, ["admin/guide.md"],
                  {"admin/guide.md": byline_day(r, today, cal)})


def distances(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    rows = [(p, r.between(15, 400) / 10) for p in r.sample(PLACES, 5)]
    planted = "".join(f"{p}: {m:.1f} miles\n" for p, m in rows)
    done = "".join(f"{p}: {m * 1.609344:.1f} km\n" for p, m in rows)
    return Filler("distances", _phrase(r, "Make admin/distances-km.txt from admin/distances.txt with every distance in kilometres, "
                                          "one decimal place (1 mile is 1.609344 km).",
                                       "Convert the distances in admin/distances.txt from miles to kilometres, one decimal place, and "
                                       "save them as admin/distances-km.txt (1 mile is 1.609344 km).",
                                       "Could you write admin/distances-km.txt, the same list as admin/distances.txt but in kilometres to "
                                       "one decimal place (1 mile is 1.609344 km)?"),
                  {"admin/distances.txt": planted}, {"admin/distances-km.txt": done}, ["admin/distances.txt"])


def phones(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    rows = []
    for f, l in _people(r, 6):
        a, b, c = r.between(100, 999), r.between(100, 999), r.between(1000, 9999)
        style = r.below(3)
        num = f"0{a} {b} {c}" if style == 0 else f"(0{a}) {b}{c}" if style == 1 else f"0{a}-{b}-{c}"
        rows.append((f"{f} {l}", num, f"0{a}{b}{c}"))
    planted = "".join(f"{n}: {p}\n" for n, p, _d in rows)
    done = "".join(f"{n}: {d}\n" for n, _p, d in rows)
    return Filler("phones", _phrase(r, "Rewrite every phone number in admin/phones.txt as digits only, with no spaces, dashes or brackets.",
                                    "In admin/phones.txt, rewrite each phone number as digits only, without spaces, dashes or brackets.",
                                    "Please strip the spaces, dashes and brackets from the phone numbers in admin/phones.txt, leaving "
                                    "only the digits."),
                  {"admin/phones.txt": planted}, {"admin/phones.txt": done}, ["admin/phones.txt"])


def spelling(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    today, cal = _cal(r, today, cal)
    slots = _slots(r, today, cal.org)
    chosen = r.sample(list(cal.org.faq_receive), r.between(2, 3)) + r.sample(list(cal.org.faq_other), r.between(1, 2))
    body = [f"# {r.choice(FAQ_TITLES)}", "", BYLINES["faq"].format(**byline(r, today, cal)), ""]
    for q, a in r.shuffled(chosen):
        body += [f"## {q}", "", a, ""]
    text = "\n".join(body)
    wrong = text.format(receive="recieve", received="recieved", **slots)
    right = text.format(receive="receive", received="received", **slots)
    # 4b: the instruction names every form that is misspelled ("received" too, when it is planted).
    two = "recieved" in wrong
    words = '"receive" and "received"' if two else '"receive"'
    # 5b, M8: the sentence agrees in number when it names two words.
    it, is_, spelling_ = ("them", "are", "misspellings") if two else ("it", "is", "misspelling")
    return Filler("spelling", _phrase(r, f"admin/faq.md spells {words} wrongly in a few places; please correct {it}.",
                                      f"Please fix the {spelling_} of {words} in admin/faq.md, which {'are' if two else 'is'} wrong in a few places.",
                                      f"In admin/faq.md, {words} {is_} misspelled in a few places; could you correct {it}?"),
                  {"admin/faq.md": wrong}, {"admin/faq.md": right}, ["admin/faq.md"], {"admin/faq.md": byline_day(r, today, cal)})


def supplies(r: Rng, today: Date | None = None, cal: Calendar | None = None) -> Filler:
    _today, cal = _cal(r, today, cal)
    rows = [(s, r.between(1, 12), r.between(45, 2500)) for s in r.sample(list(cal.org.supplies), 6)]
    planted = "item,quantity,unit_price_cents\n" + "".join(f"{s},{q},{p}\n" for s, q, p in rows)
    total = sum(q * p for _s, q, p in rows)
    return Filler("supplies", _phrase(r, "Add up the cost of admin/supplies.csv (quantity times unit price) and write it to "
                                         "admin/supplies-total.txt as `Total: 123.45`.",
                                      "Work out the total cost of admin/supplies.csv (quantity times unit price) and write it to "
                                      "admin/supplies-total.txt as `Total: 123.45`.",
                                      "Please total admin/supplies.csv, multiplying each quantity by its unit price, and save the result "
                                      "in admin/supplies-total.txt in the form `Total: 123.45`."),
                  {"admin/supplies.csv": planted}, {"admin/supplies-total.txt": f"Total: {total // 100}.{total % 100:02d}\n"},
                  ["admin/supplies.csv"])


KINDS = [contacts, meetings, holidays, trailing, todo, changelog, emails, words, distances, phones, spelling, supplies]


def choose(r: Rng, n: int, today: Date | None = None, cal: Calendar | None = None) -> list[Filler]:
    """n fillers, each of a different kind, in a seeded order. `today` is the
    instance's date (common.today), which dated chores are written around;
    `cal` is the instance's one calendar (common.calendar, R5-05), which they
    all share, and the changelog names only files the others plant."""
    if n > len(KINDS):
        raise ValueError(f"at most {len(KINDS)} fillers")
    today = today or (cal.today if cal else default_today(r))
    kinds = r.sample(KINDS, n)
    cal = cal or calendar(r.child("calendar"), today)
    made = {k.__name__: k(r.child(k.__name__), today, cal) for k in kinds if k is not changelog}
    files = frozenset(p for f in made.values() for p in f.planted)
    if changelog in kinds:
        made["changelog"] = changelog(r.child("changelog"), today, cal, files)
    return [made[k.__name__] for k in kinds]


def plant(files: Files, fillers: list[Filler]) -> None:
    for f in fillers:
        for p, c in f.planted.items():
            files.add(p, c)


def listed(fillers: list[Filler]) -> str:
    """The chores as a numbered list for a prompt."""
    return "\n".join(f"{i + 1}. {f.instruction}" for i, f in enumerate(fillers))


def steps(fillers: list[Filler]) -> list[dict]:
    return [s for f in fillers for s in f.steps()]
