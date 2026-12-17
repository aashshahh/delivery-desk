# Policy facts

Every number DeliveryDesk uses. Articles, `src/policy.py`, test drafts and gold answers all take their numbers from here.
If a number changes, change it here first, then run `uv run pytest` to find every article that still has the old one.

| ID | Topic | Rule | Audience |
|---|---|---|---|
| DDR-01 | Report window | Problems with an order must be reported within 24 hours of delivery. | Customer |
| DDR-02 | Missing, wrong or damaged items | Refund up to the price of the affected items, never more. | Customer |
| DDR-03 | Credit or cash | Partial order problems are refunded as app credit, instantly. Cash goes to the original payment method in 3 to 5 business days, and only if the order was never delivered, was cancelled by the restaurant, or was completely wrong. | Customer |
| DDR-04 | Late delivery | An order is late if it arrives more than 20 minutes after the promised time. | Customer |
| DDR-05 | Late compensation | More than 20 but less than 60 minutes late: delivery fee plus $5. 60 minutes or more late: delivery fee plus $10. Paid as app credit. | Customer |
| DDR-06 | Never delivered | Full refund including fees and tip. The customer chooses cash or app credit. | Customer |
| DDR-07 | Auto refund limit | Refunds up to $50 can be approved automatically. Anything over $50 needs a person. | Customer |
| DDR-08 | High-value order | Any refund on an order with a subtotal over $80 goes to a person. | Customer |
| DDR-09 | Refund frequency | At most 2 automatic refunds per customer in 30 days. The 3rd goes to a person. | Customer |
| DDR-10 | No double refunds | An item that was already refunded cannot be refunded again. | Customer |
| DDR-11 | Cancellation by customer | Free within 2 minutes of ordering or until the restaurant confirms, whichever comes first. No refund after that. | Customer |
| DDR-12 | Cancellation by restaurant | Full refund including fees and tip. The customer chooses cash or app credit. | Customer |
| DDR-13 | Food safety | Any allergic reaction, illness or foreign object goes to a person immediately. No automated refund decision. | Customer |
| DDR-14 | Promo credits | Expire after 30 days, or on the promo's own end date if it has one. Never paid out as cash. | Customer |
| DDR-15 | Duplicate charge | A pending duplicate disappears within 3 to 5 business days. A confirmed duplicate charge goes to a person. | Customer |
| DDR-16 | Tips | 100% of the tip goes to the courier. A tip is refunded only if the order was never delivered. | Both |
| DDR-17 | Closed restaurant | The courier waits 5 minutes after arriving, then reports it in the app. Once support confirms the closure, the courier gets full base pay and the customer gets a full refund. | Courier |
| DDR-18 | Waiting pay | After 10 minutes of waiting at the restaurant, the courier earns $0.25 per minute, up to $5 per delivery. | Courier |
| DDR-19 | Unreachable customer | The courier makes 3 contact attempts (calls and messages) and waits 10 minutes, then marks the order undeliverable and is paid in full. The food may be left at the door. The courier may keep it only if the delivery instructions say to hand it to the customer. | Courier |
| DDR-20 | Courier pay and payouts | Base pay of $3.00 plus $0.60 per mile plus tips, with a minimum of $4.50 per delivery before tips. Paid weekly, every Wednesday. Pay disputes must be filed within 7 days of the payout and are answered within 3 business days. | Courier |
| DDR-21 | Accidents and safety | Safety comes first. Call local emergency services, then report in the app within 24 hours. Every safety incident is handled by a person. | Courier |
| DDR-22 | Ratings and deactivation | A rating below 4.1 over the last 100 rated orders triggers a warning. If it keeps dropping after the 2nd warning, a person reviews the account. Only a person can deactivate an account. Appeals are open for 14 days after the decision and are answered within 5 business days. | Courier |

## Where the rulebook draft was unclear

The draft left these open, so this file picks one reading. Change any the group disagrees with.

- **Late compensation (DDR-05)** is app credit, not cash. This matches `src/policy.py`.
- **"Says delivered, but I didn't get it" and wrong-address deliveries** go to a person, because the order record alone can't settle them.
- **Report window (DDR-01)** runs from the delivery time, or from the promised time if the order never arrived. This matches `src/policy.py`.
- **Exactly 20 minutes after the promised time** is not late. This matches `src/policy.py`.
- **Promo credits (DDR-14)** follow the promo's own end date when there is one, otherwise 30 days.
- **Minimum pay (DDR-20)** is counted before tips, so a tip never reduces what we pay (DDR-16).
- **Deadlines with no start date**: 7 days for pay disputes runs from the payout, and 14 days for appeals runs from the decision.
- **COU-11 (running late)** had no rule, so it uses DDR-04 and DDR-21. **COU-13 (unsafe location)** uses DDR-21.
- **CUS-29 and CUS-30 (account)** have no rule or numbers. They only say where to find the setting.
