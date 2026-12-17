# Launch video exercise

You built a product. Now it needs a launch video.

**Your task:** build a fully deployed web application that takes a website URL and produces a 20–30-second launch video for that site, with motion and music, plus a short caption someone could post alongside it.

Deploy the complete workflow, including video generation and file delivery, on remote infrastructure so it runs independently of your computer. We should be able to open the deployed app and test the full workflow directly in the browser: enter a website URL, generate and preview the video, and download all three outputs. The deployed application must be available for independent testing after submission.

The application must provide these downloadable outputs:

| File | What |
|---|---|
| `video.mp4` | 1920×1080, 20–30 seconds, H.264, with an audio track |
| `poster.png` | a still that represents the video, 1920×1080 |
| `caption.txt` | a social post to go with it (a few sentences, no more) |

The video should feel made *for that site*: its product, its words, its look. A generic template with the site's name dropped in isn't the goal.

## Time

We expect this exercise to take about **1.5 hours**.

We will test your deployed application on **two URLs you haven't seen**. Each generation should finish in under 10 minutes, from starting the task until the results are ready to preview and download.

## What you can use

Use any language, libraries, model APIs, or coding agent, subject to the rule below.

Bring your own API accounts and any keys your implementation needs; we do not provide keys. We can reimburse API usage costs for this exercise, up to **200 CNY in total**.

Optional API sources include [OpenRouter](https://openrouter.ai/) and [Kie.ai](https://kie.ai/). You may use other providers. Choose your own models and figure out the integration yourself.

Music tracks are available in `assets/music/`. You may also use your own.

## The one rule

Don't use anything that already turns a website, repo or product into a launch, promo or demo video. That covers open-source projects, agent skills and plugins, templates, prompt packs and hosted services that do this. The rule applies to your coding agent too. `CLAUDE.md` and `AGENTS.md` tell agents the same thing; keep them in place and start your agent from this folder.

Understanding the site, deciding the story, and putting the final video together has to be your own work (with your agent). If you're not sure whether something is allowed, ask.

## What to hand in

1. A working URL for the fully deployed application, with any login credentials and brief browser testing steps. The application must remain available for independent review after submission.

2. Your source code with commit history. Initialize a Git repository if this package does not already contain one, and commit as you go; we read the history.

3. `NOTES.md`: briefly explain your key decisions and limitations, how you checked the actual outputs, and any changes you made in response. State the total time you spent. Format is up to you.

4. Upload the complete AI collaboration sessions for this exercise with your submission. Include the prompts, responses, and agent actions from every AI tool or agent you used, from start to finish. Native session exports are preferred; if export is unavailable, provide a readable conversation/action log. A summary alone is not sufficient.

## What we care about

Meeting the output specifications is the baseline. We also care about the decisions behind the result and the evidence you use to judge it.

- **Product sense.** Do you understand the product, its audience and its core value? Does the video choose the right story and information to communicate what matters?
- **Taste.** Does the video show strong visual and editorial judgment? Does it feel coherent, polished and right for the product?
- **Engineering.** Does the deployed application run end to end without your intervention? Is the implementation understandable and practical to change?
- **Judgment and verification.** What did you prioritize, and why? How did you balance quality, generation time, and cost? What did you learn from checking actual outputs, and how did you respond? You should be able to explain your decisions, including when using AI assistance.

Have fun with it.
