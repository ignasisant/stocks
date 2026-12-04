---
id: ai-portfolio-analysis
path: start
title: AI to analyse your portfolio: what it gets right and wrong
minutes: 5
as_of: 2026-12-03
published: 2026-12-03
terms: diversification, cost_basis, fifo, investment_thesis
app: profile?tab=mcp
slug: ai-to-analyze-your-portfolio
description: What ChatGPT or Claude can do with your portfolio, where it goes wrong if you just paste your holdings, and how to connect it to your real data with MCP.
---
Pasting your portfolio into ChatGPT or Claude and asking for an opinion is tempting. Sometimes it works, and sometimes you get a convincing answer built on made-up numbers. The difference is where the figures come from.

## What it does well
- **Explaining.** What TWR is, why your ETF charges a fee, what the two-month rule changes.
- **Summarising.** Quarterly results, a news story, what a company said on its call.
- **Arguing an idea.** Give it your thesis on a stock and ask it to find the weak spots.
- **Sorting.** Given complete data, spotting what weighs too much or which sector repeats.

## Where it goes wrong
- **Prices.** Without a live source it uses the ones it remembers, which can be months old. With quantities and no prices it cannot work out what each position weighs.
- **Your real cost.** It does not know the order you bought in, so it cannot do **FIFO**, and without FIFO there is no correct taxable gain.
- **Currencies.** It mixes dollars and euros unless you give it each date's rate.
- **Confidence.** A sure tone does not make a figure right. If it tells you where a stock is heading, be wary.

## The fix: let it read your data
AI gets it right when it does not have to remember or estimate, but asks a tool that calculates. That is what **MCP** (Model Context Protocol) is for: an open standard for connecting an assistant to a data source. The assistant asks, the tool returns the calculated figure, and the AI explains it.

So "how much tax if I sell half my Apple?" is not answered from memory: it is calculated from your real purchases, in your currency and by FIFO.

## How to connect it
In MyBrainStock, go to **Profile → MCP**, pick your app and copy the connector address.
- **Claude** (web or desktop): Customize → Connectors → + Add → Add custom connector, and paste the address there (not in a chat). Any plan works, free included.
- **ChatGPT:** only on Business, Enterprise or Edu, from the web: Plugins → + → Add custom MCP server.
- **Codex, Cursor, VS Code or Gemini CLI:** the tab gives you the exact line or block to paste.

When you connect, you see what data it asks for. By default it can only **read**. To let it record trades you have to tick the write box, and even then it shows you each change before making it. You can disconnect it at any time.

## Questions that work
- Which position weighs most, and how much has it added this year?
- If I sell my biggest losers today, how much can I offset on my tax return?
- How much of my portfolio depends on the dollar?
- Check my thesis on this stock against its latest results.

## The limit
Even an AI connected to your data is not an adviser. It gives you correct figures and arguments to think with; the decision to buy or sell is yours.

MyBrainStock has this assistant built into the app, with your portfolio already read, and also offers it as an MCP connector so you can use it from the AI you already use.
