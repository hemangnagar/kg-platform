# Enron email (CMU release)

Pack `enron` v1, run 2026-12-11 18:20.

## Size

- Documents: 254204
- Entities: 179315 (168313 after merging)
- Edges: 2129249
- Flags: 4050

| Entity type | Count |
|---|---|
| EmailAddress | 87158 |
| Person | 57037 |
| Organization | 21278 |
| Deal | 7387 |
| Location | 6455 |

| Relationship | Count |
|---|---|
| TO | 1135955 |
| SENT | 254203 |
| BCC | 237355 |
| CC | 237355 |
| EMAILED | 195069 |
| WORKS_FOR | 33846 |
| USES | 24325 |
| PARTY_TO | 3532 |
| INVOLVED_IN | 2914 |
| INSTRUCTED | 1814 |
| MET_WITH | 1487 |
| REPORTS_TO | 1394 |

Edges by lane: derived 195069, resolve 24325, structured 1864868, text 44987

## Text lane

- documents_ok: 241032
- documents_without_text: 13172

Facts rejected by the quote check:

- entity: name not in text: 139693
- relationship: ref to a rejected or missing entity: 20444
- relationship: entity types don't fit the relationship: 6472
- entity: quote not in text: 5982
- flag: quote not in text: 235
- relationship: quote not in text: 172

## Cost

- Estimate for 241032 documents on claude-haiku-5-5 (batch): $24.22 ($24.78 if the cache never hits)

| LLM service | Model | Kind | Requests | Input | Cache reads | Output | Cost |
|---|---|---|---|---|---|---|---|
| anthropic | claude-haiku-5-5 | batch | 12900 | 109351948 | 32719689 | 41696216 | $16.0557 |

Total spent: $16.0557 (cap $5.00)

## Patterns

### offline_requests

Emails asking to take a conversation out of email.

Status: ok, 200 results.

1. Status of issues re: PG&E Interconnect
   > I reinforced the importance of communication between the companies, 
both formal and informal
2. CFTC issues in Norway
   > I have mixed feelings that are difficult to put down in writing and 
I'm hoping we can take a few minutes in New Orleans to discuss
3. Re: Duke Energy International
   > Duke Energy International that 
is doing the deal down in Argentina
4. RE: Registration Process Questions
   > We would prefer that the ROETA be executed off-line.
5. Independent Docs
   > Call me to go over a few points

### destruction_late_2001

Emails about destroying documents between October and December 2001.

Status: ok, 200 results.

1. FW: E Mail Lists
   > Please save these files to a diskette for me
2. RE: Fortune
   > Let's make sure no-one does anything internally so people notice it.
3. New WorldCom Calling Card
   > destroyed my old card
4. Draft of E-Mail Retention Policy
   > All eMail messages placed in folders will be destroyed after one calendar year
5. Bid/Ask
   > We need to do a complete document sweep for all relevant documents.

### accounting_concerns

Emails where someone says the numbers or the accounting look wrong.

Status: ok, 200 results.

1. Re: Burns & Roe
   > one error in a contract could cause the 
entire project to be put on the balance sheet.
2. Re: SCE Counter Claim -- Underreporting of Volumes -- Confidential -- Attorney Work Product
   > SCE was calculating the "cost to the
market" from the  EES/EEMC underreporting
3. Re: OSLO UPDATE
   > is proving costly 
(trading margins in Oslo are currently tight)
4. SEMPRA
   > this could create a significant tax issue for ECT (Houston)
5. Form Revisions
   > the resulting concerns of Mark 
Haedicke with the integrity of our forms

### market_manipulation

Emails that describe moves meant to push market prices.

Status: ok, 200 results.

1. Email:10026060.1075846670671.JavaMail.evans@thyme
   > ENA 
could purchase an "out of the money" call option essentially cost free
2. Forwards vs. Futures
   > physical buy sells are futures contracts
3. Cal PX
   > scheduling 3000 mw at 
Silver Peak when there is  15 mw of physical  capacity
4. gas prices
   > There is an elevated basis reflecting pipeline companies monopolizing 
capacity, as well as hoarding of capacity by contracts.
5. Dutch Electricity situation - receipt of invoices for non-delivery of physical power by ECTRL
   > our traders are choosing not 
to deliver power to our customers for certain of the hours when prices are at 
their highest

### bridge_people

People who connect otherwise separate groups.

Status: ok, 20 results.

1. Outlook Team
2. Sally Beck
3. Ken Lay
4. Dave Forster
5. Technology Enron

### contact_bursts

Pairs whose email volume jumped in one month.

Status: ok, 50 results.

1. James Saunders / Rod Hayslett in 2001-11
2. Tom Chapman / Casey Evans in 2001-10
3. Samuel Schott / Bernice Rodriguez in 2001-03
4. Heather Kroll / Joe Stepenovitch in 2001-10
5. Fang Chang / John Postlethwaite in 2001-10

### groups

Clusters of people who mostly email each other.

Status: ok, 13 results.

1. Group 1: 3774 members around Outlook Team
2. Group 2: 3371 members around Sally Beck
3. Group 3: 2240 members around Diane Becker
4. Group 4: 1957 members around Lillian Carroll
5. Group 5: 1290 members around Dana Jones

### multi_deal_people

People tied to more than one deal (Cypher; needs Neo4j).

Status: skipped: needs Neo4j (set KG_NEO4J_URI), 0 results.


### concern_recipients

Who received emails raising accounting concerns (Cypher; needs Neo4j).

Status: skipped: needs Neo4j (set KG_NEO4J_URI), 0 results.


## Merges

- name: 9530
- fuzzy_name: 1465
- alias: 7
