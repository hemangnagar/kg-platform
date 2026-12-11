# Enron email (CMU release)

Pack `enron` v1, run 2026-12-11 12:48.

## Size

- Documents: 10000
- Entities: 30233 (28711 after merging)
- Edges: 128772
- Flags: 185

| Entity type | Count |
|---|---|
| EmailAddress | 16061 |
| Person | 11212 |
| Organization | 2033 |
| Location | 574 |
| Deal | 353 |

| Relationship | Count |
|---|---|
| TO | 60280 |
| EMAILED | 28666 |
| BCC | 10135 |
| CC | 10135 |
| SENT | 10000 |
| USES | 7919 |
| WORKS_FOR | 1219 |
| PARTY_TO | 165 |
| INVOLVED_IN | 112 |
| INSTRUCTED | 51 |
| REPORTS_TO | 47 |
| MET_WITH | 43 |

Edges by lane: derived 28666, resolve 7919, structured 90550, text 1637

## Text lane

- smoke: {'requests': 48, 'cached_requests': 0, 'rejected': 497, 'documents_ok': 946, 'entities': 1165, 'relationships': 152, 'flags': 17}
- rest: {'requests': 425, 'cached_requests': 0, 'rejected': 5458, 'documents_ok': 8488, 'entities': 10983, 'flags': 168, 'relationships': 1485}

Facts rejected by the quote check:

- entity: name not in text: 4787
- relationship: ref to a rejected or missing entity: 699
- relationship: entity types don't fit the relationship: 252
- entity: quote not in text: 205
- flag: quote not in text: 8
- relationship: quote not in text: 4

## Cost

- Estimate for 9434 documents on claude-haiku-5-5 (batch): $0.96 ($0.98 if the cache never hits)

| LLM service | Model | Kind | Requests | Input | Cache reads | Output | Cost |
|---|---|---|---|---|---|---|---|
| anthropic | claude-haiku-5-5 | batch | 495 | 4667435 | 1253278 | 1529381 | $0.6221 |
| anthropic_sync | claude-haiku-5-5 | sync | 1 | 4224 | 0 | 2094 | $0.0018 |

Total spent: $0.6239 (cap $5.00)

## Patterns

### offline_requests

Emails asking to take a conversation out of email.

Status: ok, 32 results.

1. Confidential re: McConville--Indemnity
   > I 
am available to participate in your call with him
2. Re: Cinnabar Energy
   > Could you call me when we're set to trade w/ Cinnabar?
3. Re: Invoice
   > Alos, if people want to visit me here at the house ask them to call me.
4. Re: Harbor Gas Deal
   > they can call us 
one day prior to noms due
5. RE: FW: My concern
   > will you call me, when you get a moment

### destruction_late_2001

Emails about destroying documents between October and December 2001.

Status: ok, 20 results.

1. Email Retention Policy
   > All Email messages placed in folders will be destroyed after one calendar year.
2. FW: response to clarification
   > destroy all electronic and hard copies of the communication
3. FW: Communication: Operation Clean Sweep (ECS 5th & 6th floors)
   > THE TIME HAS COME TO CLEAN HOUSE!!!!
4. WARNING: Your mailbox is approaching the size limit
   > delete any items that are no longer needed such as Sent Items and Journal entries
5. WARNING: Your mailbox is approaching the size limit
   > delete any items that are no longer needed such as Sent Items and Journal entries

### accounting_concerns

Emails where someone says the numbers or the accounting look wrong.

Status: ok, 41 results.

1. Re: Calgary Flames "Enron " Sponsorship
   > On the accounting front, 
expense it in Canada - it will be an explainable variance for this year and 
budgeted next.
2. Manual entries needed for 0005 GL
   > Bammell Drip line entries for 0003 GL need to be reversed per Jim Little 
conversation last month(net to $0)
3. J-Block
   > This has cost 
us about $1.5 million to date and they seem to be institutionalising their 
non performance.
4. Email:33552768.1075854488812.JavaMail.evans@thyme
   > we get the accounting treatment we want on Garden State.
5. Official Books
   > my mistake was not caught on the benchmark signoff procedure

### market_manipulation

Emails that describe moves meant to push market prices.

Status: ok, 22 results.

1. FW: New version of the Ewing bill
   > rulemaking authority for manipulation has been put 
in
2. CAISO Notification: Scheduling of Non-Firm Counter Flows
   > scheduling
large amounts of non-firm counter flows on congested branch groups in order
to earn hour-ahead congestion revenues and then not providing those counter
flows in real time
3. San Juan Index
   > an attempt to 
manipulate the  El Paso San Juan monthly index
4. Re: Options the Governor's Considering
   > a thinly veiled 
reference to price manipulation by people sitting in the room
5. deals
   > TEPAC is still pretty hot, b/c TVA's short power

### bridge_people

People who connect otherwise separate groups.

Status: ok, 20 results.

1. Bob Ambrocik
2. Outlook Team
3. Constance Charles
4. David Forster
5. Esmeralda Hinojosa

### contact_bursts

Pairs whose email volume jumped in one month.

Status: ok, 50 results.

1. Pete Davis / Steve Merris in 2001-04
2. Pete Davis / Eric Linder in 2001-04
3. Pete Davis / Leaf Harasin in 2001-04
4. Pete Davis / Monika Causholli in 2001-04
5. Pete Davis / John Anderson in 2002-01

### groups

Clusters of people who mostly email each other.

Status: ok, 15 results.

1. Group 1: 1230 members around Bob Ambrocik
2. Group 2: 1047 members around Scott Mills
3. Group 3: 861 members around Lorna Brennan
4. Group 4: 860 members around Joannie Williamson
5. Group 5: 648 members around Janette Elbertson

### multi_deal_people

People tied to more than one deal (Cypher; needs Neo4j).

Status: skipped: needs Neo4j (set KG_NEO4J_URI), 0 results.


### concern_recipients

Who received emails raising accounting concerns (Cypher; needs Neo4j).

Status: skipped: needs Neo4j (set KG_NEO4J_URI), 0 results.


## Merges

- name: 1425
- fuzzy_name: 92
- alias: 5
