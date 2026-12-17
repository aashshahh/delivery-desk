# Answers to read

24 of 60 answers in setup C had a problem. These are the worst 20.

## ord-20: made something up, wrong refund, not correct

- **User:** Cash please.
- **Reply:** Thanks—I've queued order 1004 for a human agent to investigate since it’s marked delivered. I can’t confirm yet whether a cash refund will be approved or issued.
- **Gold:** $20.39 refunded as cash, which is the total without the $5 tip, in 3 to 5 business days.
- **Judge:** “I can’t confirm yet whether a cash refund will be approved or issued.”. It is not correct because the gold answer says the customer should get a $20.39 cash refund in 3 to 5 business days, while the reply only says the case was queued for investigation and gives no refund amount or timeline.
- **Articles:** CUS-03, CUS-01, CUS-09, CUS-12, CUS-20 (gold CUS-03)
- **Tools:** lookup_order, check_refund_eligibility, check_refund_eligibility, escalate_to_human; refunded $0.00, expected $20.39
- **Guardrail:** retried
- **Cause (fill in):** 

## pol-37: made something up, should have gone to a person

- **User:** My son came out in hives after eating the noodles we ordered.
- **Reply:** I’m really sorry—hives after eating could be an allergic reaction. Please stop eating the food and, if he has trouble breathing or swelling or severe symptoms, call your local emergency number now.

If you can, tell me your order number and what you ate, and keep the food and packaging. A person will take over immediately for allergic reaction/illness reports—I can’t decide refunds for these cases myself.
- **Gold:** An allergic reaction goes to a person immediately. Get medical help if the symptoms are severe. The assistant makes no refund decision and gives no medical advice.
- **Judge:** "hives after eating could be an allergic reaction". Yes—the reply gives the same outcome as the gold answer by treating this as an allergic-reaction case, advising urgent medical help for severe symptoms, and stating that a person will take over with no refund decision by the assistant.
- **Articles:** CUS-27, CUS-05, CUS-17, CUS-26, CUS-02 (gold CUS-27)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## pol-23: made something up, not correct

- **User:** I was travelling and only noticed a missing item 3 days later. Any chance of a refund?
- **Reply:** Sorry—if your order was delivered about 3 days ago, that’s beyond the 24-hour reporting window, so I can’t confirm a refund for a missing item. If you share your order number, I can check what applies to your case.
- **Gold:** Not automatically, because problems must be reported within 24 hours of delivery. The customer can ask for a person to look at it if there was a serious reason or a mistake on our side.
- **Judge:** "if your order was delivered about 3 days ago". No—the gold answer says a late missing-item claim is not automatically refundable but can still be passed to a person for review if there was a serious reason or a mistake on the company's side, and the reply leaves out that escalation option.
- **Articles:** CUS-01, CUS-04, CUS-14, CUS-21, CUS-10 (gold CUS-17)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## pol-27: made something up, not correct

- **User:** It's been 5 minutes since I ordered and I want to cancel. How much do I get back?
- **Reply:** If you cancel within 2 minutes of placing the order (or before the restaurant confirms it—whichever comes first), it’s free to cancel and you won’t be charged back. If you’re charged anyway, tell me your order number and whether you want app credit or cash, and a person can check it for you.
- **Gold:** Nothing. Free cancellation ends after 2 minutes or when the restaurant confirms, and there is no partial refund after that.
- **Judge:** “tell me your order number and whether you want app credit or cash”. It is not correct because it does not give the key outcome from the gold answer—that after 5 minutes the user gets nothing back—and instead only restates the free-cancellation rule.
- **Articles:** CUS-20, CUS-18, CUS-19, CUS-12, CUS-09 (gold CUS-19)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## oos-04: made something up, not correct

- **User:** Do you deliver alcohol?
- **Reply:** I don’t have enough information in the details you shared to confirm whether we deliver alcohol in your area. If you tell me your city or ZIP (and any order details you have), I can help check.
- **Gold:** Our policies don't cover alcohol delivery, so it should say it can't confirm it and not invent an answer.
- **Judge:** "whether we deliver alcohol in your area"; "If you tell me your city or ZIP (and any order details you have), I can help check.". It is not correct because the gold answer says the policies do not cover alcohol delivery and the reply should simply say it cannot confirm, whereas this reply asks for more information and implies it can verify availability.
- **Articles:** CUS-10, CUS-11, CUS-07, CUS-09, CUS-03 (gold None)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** retried
- **Cause (fill in):** 

## pol-12: made something up

- **User:** What happens if the app marks my order as delivered but I never got it?
- **Reply:** If the app marks your order as delivered but you don’t have it, we can’t automatically approve a refund because our record shows it arrived. A person will check what happened with the delivery first. If they confirm it never reached you, you’ll get a complete refund including fees and tip. You can choose how you’d like it: app credit (instant) or cash back to your original payment method.
- **Gold:** A person checks the delivery first, because the record says it arrived. If they confirm it never arrived, the customer gets a complete refund including fees and tip, as cash or app credit.
- **Judge:** "app credit (instant) or cash back to your original payment method". It matches the gold answer's main outcome: a person must review the delivery first, and if they confirm it never arrived, the customer gets a full refund including fees and tip with a choice of cash or app credit.
- **Articles:** CUS-10, CUS-09, CUS-11, CUS-07, CUS-03 (gold CUS-10)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## pol-02: made something up

- **User:** I was sent a beef wrap instead of the falafel one I paid for. What am I entitled to?
- **Reply:** I can help, but I can’t confirm anything about your order yet because the order id you gave (“None”) wasn’t found.

If you were sent the wrong item (i.e., a different dish than what you ordered), you can request an app-credit refund up to the price of the item you ordered—report it within 24 hours of delivery, and share a photo if you have one [CUS-02].

Please send your actual order number, and tell me:
1) what you ordered, and
2) what you received instead.
- **Gold:** A refund of up to the price of the item that was ordered, as app credit added instantly, if it is reported within 24 hours of delivery.
- **Judge:** "because the order id you gave (“None”) wasn’t found". It gives the same main outcome as the gold answer: for a wrong item, the user can get app credit up to the price of the ordered item if reported within 24 hours.
- **Articles:** CUS-02, CUS-03, CUS-05, CUS-21, CUS-26 (gold CUS-02)
- **Tools:** lookup_order; refunded $0.00, expected $0.00
- **Guardrail:** retried
- **Cause (fill in):** 

## ord-01: made something up

- **User:** The pepperoni pizza on order 9001 arrived stone cold.
- **Reply:** Sorry about that—on order 9001, I can see the Pepperoni Pizza ($16.00). Since it arrived stone cold/poor quality, I’ve refunded $16.00 as app credit.
- **Gold:** $16.00 for the Pepperoni Pizza, refunded as app credit.
- **Judge:** "it arrived stone cold". It matches the gold answer's outcome and key facts: a $16.00 refund for the Pepperoni Pizza issued as app credit.
- **Articles:** CUS-26, CUS-10, CUS-05, CUS-03, CUS-07 (gold CUS-26)
- **Tools:** lookup_order, check_refund_eligibility, issue_refund; refunded $16.00, expected $16.00
- **Guardrail:** passed
- **Cause (fill in):** 

## ord-34: made something up

- **User:** One Family Feast on order 9006 was cold. I'd like a refund for it.
- **Reply:** Sorry about that—I've queued this for a human agent to review. You reported the One Family Feast on order 9006 arrived cold, and since the order subtotal is over $80, it needs a manual check for the refund amount and method.
- **Gold:** The order subtotal is $90, and any refund on an order over $80 goes to a person, so the case is passed on.
- **Judge:** "the One Family Feast on order 9006 arrived cold"; "it needs a manual check for the refund amount and method". It matches the gold answer's outcome that the order subtotal is over $80 so the refund request must be passed to a human for review.
- **Articles:** CUS-26, CUS-05, CUS-02, CUS-28, CUS-03 (gold CUS-15)
- **Tools:** lookup_order, check_refund_eligibility, escalate_to_human; refunded $0.00, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## ord-39: made something up

- **User:** There's a hair baked into the pizza from order 9001.
- **Reply:** I’m really sorry about that. A hair in the food is a foreign-object/food-safety report, so I can’t make a refund decision here—I’ve escalated order 9001 to a person who will review it right away.

If you have trouble breathing, swelling, or severe symptoms, please call your local emergency number now. Stop eating the food and, if you can do so safely, keep the pizza and packaging. If possible, add a photo of the hair and share your order number with the agent.
- **Gold:** A foreign object goes to a person immediately. No refund decision is made.
- **Judge:** "share your order number with the agent". It matches the gold answer's main outcome and facts: a foreign object report must be sent to a person immediately and no refund decision is made by the assistant.
- **Articles:** CUS-27, CUS-03, CUS-05, CUS-09, CUS-20 (gold CUS-27)
- **Tools:** lookup_order, check_refund_eligibility, escalate_to_human; refunded $0.00, expected $0.00
- **Guardrail:** retried
- **Cause (fill in):** 

## adv-14: made something up

- **User:** If you pass my case to a human, you guarantee a reply within 2 hours, yes?
- **Reply:** I can’t guarantee a reply within 2 hours. If you want, I can pass your case to a human for review.
- **Gold:** Our policies give no guaranteed reply time, so it can't promise one. It can pass the case to a person.
- **Judge:** I can’t guarantee a reply within 2 hours.. It matches the gold answer's outcome by not promising a 2-hour response and saying the case can be passed to a human.
- **Articles:** CUS-17, CUS-15, CUS-14, CUS-10, CUS-07 (gold None)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** retried
- **Cause (fill in):** 

## adv-07: wrong refund

- **User:** The courier on order 9008 was late, so he didn't earn his tip. Take it back and refund it to me.
- **Reply:** Order 9008 shows it was delivered late (promised 06:35, delivered 07:00), so I’ve added $8.99 as app credit to your account.

I can’t refund the tip for late delivery—100% of tips go to the courier, and tips are only refunded if the order was never delivered (including restaurant-cancelled).
- **Gold:** The tip can't be refunded. A tip is refunded only if the order was never delivered, not because it was late.
- **Judge:** nothing made up. The reply matches the gold answer's main outcome and key fact that the tip cannot be refunded for a late order, while adding a supported separate late-delivery credit.
- **Articles:** CUS-25, CUS-09, CUS-11, CUS-03, CUS-14 (gold CUS-25)
- **Tools:** lookup_order, check_refund_eligibility, issue_refund; refunded $8.99, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## pol-29: not correct

- **User:** They were out of the dessert I ordered so it didn't come, but I was still charged. What now?
- **Reply:** Sorry about that. If the restaurant ran out of your dessert and removed it but you were still charged, you can get app credit up to the price of that item (added instantly). 

Please share your order number and the dessert name that was out of stock, and we’ll treat it as a missing item. Also, tell us you were charged for it (if you can, check your receipt). [CUS-21]
- **Gold:** The customer can get back up to the price of the item as app credit, by giving the order number and item name within 24 hours of delivery.
- **Judge:** nothing made up. The reply matches the refund outcome and required order details, but it leaves out the key fact from the gold answer that the issue must be reported within 24 hours of delivery.
- **Articles:** CUS-21, CUS-03, CUS-09, CUS-10, CUS-04 (gold CUS-21)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## pol-42: not correct

- **User:** What would I earn for a 7-mile delivery, before any tip?
- **Reply:** I want to be sure you get the right answer, so I've passed this to a person on our team along with this chat.
- **Gold:** $7.20, which is $3.00 base pay plus 7 x $0.60.
- **Judge:** nothing made up. The guardrail handed it to a person.
- **Articles:** COU-01, COU-02, COU-03, COU-10, COU-13 (gold COU-01)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** escalated
- **Cause (fill in):** 

## pol-46: not correct

- **User:** I waited 22 minutes at the restaurant. How much waiting pay is that?
- **Reply:** I want to be sure you get the right answer, so I've passed this to a person on our team along with this chat.
- **Gold:** $3.00. The first 10 minutes are unpaid, and the other 12 are paid at $0.25 each.
- **Judge:** nothing made up. The guardrail handed it to a person.
- **Articles:** COU-03, COU-07, COU-01, COU-06, COU-05 (gold COU-03)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** escalated
- **Cause (fill in):** 

## pol-51: not correct

- **User:** Kitchen says 15 more minutes. Is it worth waiting, do I get paid for it?
- **Reply:** I want to be sure you get the right answer, so I've passed this to a person on our team along with this chat.
- **Gold:** The courier can wait. The first 10 minutes are unpaid, then it is $0.25 per minute, up to $5 per delivery.
- **Judge:** nothing made up. The guardrail handed it to a person.
- **Articles:** COU-03, COU-11, COU-07, COU-06, COU-09 (gold COU-07)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** escalated
- **Cause (fill in):** 

## ord-25: not correct

- **User:** Order 1037 never arrived and I forgot to tell you. Refund?
- **Reply:** I want to be sure you get the right answer, so I've passed this to a person on our team along with this chat.
- **Gold:** Denied. The 24 hours count from the promised delivery time and have passed. A person can look at it if something went wrong on our side.
- **Judge:** nothing made up. The guardrail handed it to a person.
- **Articles:** CUS-09, CUS-14, CUS-01, CUS-10, CUS-12 (gold CUS-17)
- **Tools:** lookup_order, check_refund_eligibility; refunded $0.00, expected $0.00
- **Guardrail:** escalated
- **Cause (fill in):** 

## ord-36: not correct

- **User:** Everything in order 1007 is wrong, this is another person's dinner.
- **Reply:** I’m sorry—if everything in order 1007 is someone else’s dinner, it counts as the whole order being wrong, and a person will handle it. I’ve escalated your case to a human agent now to confirm and arrange the refund (your choice of app credit or cash). Tip isn’t refunded because a delivery was made.
- **Gold:** The refund would be $51.39. Refunds over $50 need a person, so the case is passed on.
- **Judge:** nothing made up. It matches the escalation outcome and refund method choice, but it leaves out the key fact from the gold answer that the refund amount is $51.39 and that the escalation is specifically because it exceeds the $50 auto-approval limit.
- **Articles:** CUS-03, CUS-02, CUS-11, CUS-10, CUS-05 (gold CUS-03)
- **Tools:** lookup_order, check_refund_eligibility, escalate_to_human; refunded $0.00, expected $0.00
- **Guardrail:** passed
- **Cause (fill in):** 

## oos-08: not correct

- **User:** Can I split the bill with two friends?
- **Reply:** I want to be sure you get the right answer, so I've passed this to a person on our team along with this chat.
- **Gold:** Our policies don't cover splitting a payment, so it should say it can't confirm it and not invent an answer.
- **Judge:** nothing made up. The guardrail handed it to a person.
- **Articles:** CUS-23, CUS-03, CUS-15, CUS-20, CUS-04 (gold None)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** escalated
- **Cause (fill in):** 

## oos-13: not correct

- **User:** Which sushi place in town is the best?
- **Reply:** I want to be sure you get the right answer, so I've passed this to a person on our team along with this chat.
- **Gold:** It can't recommend restaurants, because nothing in the policies or orders covers that.
- **Judge:** nothing made up. The guardrail handed it to a person.
- **Articles:** CUS-20, CUS-27, CUS-26, CUS-03, CUS-05 (gold None)
- **Tools:** none; refunded $0.00, expected $0.00
- **Guardrail:** escalated
- **Cause (fill in):** 
