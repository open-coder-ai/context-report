# What context costs in money

`check` tells you tokens and never a price. The price depends more on your model, on how many requests a session has and
on the cache than on the plugin, and prices change. This page has the formula, so that you can put in your own.

If you pay a fixed price per month, no token has a price of its own. Then the tokens still take room in the context, and
they count towards your limits.

## The formula

An agent sends its whole context again with every request. What stands in every session is therefore paid for many times,
but only the first time at the full price: after that it mostly comes from the cache, which is far cheaper.

```text
cost = tokens / 1,000,000 × (write price + (requests - 1) × read price)
```

- **tokens**: the number `check` gives for every session. For a skill that was used, take its own number, and only the
  requests that come after it.
- **requests**: how often the agent asks the model. Each tool call is about one more request.
- **write price** and **read price**: what your model costs for a million tokens written to the cache, and read from it.

Each pause that is longer than the cache lasts adds one more write.

## One example

Anthropic's prices on 2026-12-23, from its [pricing page](https://platform.claude.com/docs/en/about-claude/pricing), for
a cache that lasts 5 minutes. A plugin that adds 3,224 tokens to every session, in a session of 100 requests without a
long pause:

| Model | Write, per million | Read, per million | The plugin in this session |
| :--- | ---: | ---: | ---: |
| Claude Haiku 5.5, up to 100,000 tokens in a request | $0.125 | $0.01 | $0.004 |
| Claude Fable 5.2 | $10.00 | $0.20 | $0.096 |

A long session leaves the first price: a request to Claude Haiku 5.5 with more than 100,000 tokens in it, cached ones
included, costs five times as much for each token.

100 requests are an example and not a usual session: we have not measured what is usual. The number of tokens is an
estimate too. For Claude, the real one is most likely between 8% less and 17% more.

What the model writes, and what the plugin makes it read and run, often costs more than this. It is not in the formula.
