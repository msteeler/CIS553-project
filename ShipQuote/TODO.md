LOGIN:
- look into setting up a proper backend to store passwords securely; currently, they are still accessible simply via devtools
- show different behaviors after redirect depending on whether the user is a contractor, RFQ analyst, shipping company, or admin
- Redirect user back to the login page whenever they try to access a main page when they aren't logged in

SIGNUP:
- move the .css file from signupstyle.css to style.css (or maybe look into partitioning style.css more? It's getting a bit bulky. It needs to be un-AI-ified regardless)
- add link to login page

HEADER:
- add a "logout" button somewhere (this could also be in profile)

DASHBOARD:
- only make contractors/companies able to read the full RFQ's and submit to them
- add the page that displays the full RFQ's
- make the # Opportunities object display the correct amount
- make it properly display submitted bids (not just the dummy one stored in there)

PROFILE:
- make it so only analysts can see their RFQ's
- add separate modules for the other roles (contractor has active bid list, thigns like that)
- add different ways to distinguish the status of a bid (in progress, submitted, etc)
- maybe more profile info, but this is less important

CREATE RFQ:
- add the ability to upload a pdf or docx to the description of the "Describe your RFQ" module (with Docling functionality)
- finish the rest of the pipeline duh
- once done with the pipeline, there should be a "Submit" button that will hold the RFQ for review by an admin before officially sending it to be viewed on the dashboard

IF WE HAVE TIME:
- send amendment to RFQ if it's already pushed
