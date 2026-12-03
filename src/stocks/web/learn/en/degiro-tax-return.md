---
id: degiro-tax-return
path: tax-es
title: DEGIRO shares on your 2026 Spanish tax return
minutes: 5
as_of: 2026-12-03
published: 2026-12-03
terms: tax_return, withholding_tax, form_720, fifo
app: import
slug: declare-degiro-spanish-tax
description: What to download from DEGIRO, why the draft return leaves your trades out, which boxes to use, and when Form 720 applies. For Spanish tax residents.
---
DEGIRO serves Spain through flatexDEGIRO, a German bank. That has one direct consequence: **your trades are not in the draft return** (borrador). Sales and dividends are yours to enter. These are the steps.

## What to download
- **The transactions CSV**, under Activity → Transactions → Export. Ask for the full period, from your first purchase: to know which shares you sold, **FIFO** needs the price of every purchase, even years back.
- **The annual report**, under Inbox → Documents. It usually appears between late February and early March. Use it to reconcile dividends and withholding, not as your final gains figure: check that against a FIFO calculation in euros.
- **The account statement**, to see each dividend and its withholding on separate lines.

## What you have to check yourself
- **Fees count.** What you paid to buy adds to the cost; what you paid to sell comes off what you received. The CSV has them in their own column.
- **The exchange rate, per trade.** DEGIRO converts on the spot (AutoFX), and the CSV records the rate used and the euro value of each trade. Use that value on each date, never the 31 December rate.
- **Dividends, gross.** The return takes the amount before withholding. What the source country withheld (15 % in the US with the W-8BEN) comes back through the **double-taxation deduction**. If you receive dividends from Spanish companies, check the report for a 19 % withholding: if it was taken, that comes off too.

## An example
You buy 20 shares at $100 ($2,000) with the euro at $1.08: that is €1,851.85, plus a €2 fee, so **€1,853.85** of cost. You sell them at $110 ($2,200) with the euro at $1.10: €2,000.00, less a €2 fee, so **€1,998.00**.

In dollars you made 10 %. The gain you declare is **€144.15**, 7.8 %: the dollar got cheaper while you held the shares, and the fees come off too.

## Where it goes on the return
These are the boxes on the 2025 return form; check the numbering when the 2026 one comes out.
- **Sales:** capital gains and losses from selling listed shares. One line per security, with what you received and what you paid, in euros.
- **Dividends:** box **0029**, at the **gross** amount.
- **Tax withheld abroad:** box **0588**, the international double-taxation deduction, up to the treaty limit.

## Form 720
Your securities are held outside Spain and DEGIRO does not file Form 720 for you. If your **securities block** abroad, across all your brokers, is over **€50,000** on 31 December, file it before **31 March**.

## The usual mistake
Copying the result DEGIRO's portfolio screen shows. That figure does not follow the lot-by-lot FIFO order the tax office requires, and it mixes what you sold with what you still hold.

MyBrainStock imports DEGIRO's transactions CSV and does these calculations: FIFO, euros at each trade's rate, fees inside the cost, the two-month rule, and the gross of each dividend with its withholding. It helps you prepare your return; it is not tax advice. If your situation is complex, see a tax adviser.
