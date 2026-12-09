# ISA407 Final Project: AI Prompt Record

This record covers the prompts available in the project log and the subsequent Codex conversation. The wording is presented in English. Translations preserve the intent of the original requests; short follow-ups include enough context to identify the file or issue they referred to.

## Earlier project work (Doubao)

These entries come from the existing team log, which identifies Doubao as the assistant. They are grouped by task.

### Project scoping

1. We first picked *Empresses in the Palace* but the plot is too entangled across episodes. We want to switch to an episodic drama where each case closes within one or two episodes. Suggest candidates and argue for one.
2. Why do we need three systems at all? Is this only to show that system three is better?
3. Our draft says the classifier must exceed 96.5% accuracy.

### Data and event knowledge base

4. One event can be revealed in several steps. Convert the single-level event table into an event table plus a stage table, with a trigger second and an unlock second for every stage.
5. Audit the exported train/validation/test CSVs: duplicate texts across splits, empty fields, label distribution per episode.
6. Recompute the test metrics after removing test rows whose text also appears in train.

### Supervised baselines

7. Write a rule baseline: if one clause contains both a character name and an outcome word, label it as spoiler.
8. Use a frozen Chinese BERT encoder and train a logistic-regression head on the CLS vector.
9. Give me a reproducible, fast baseline: character n-gram TF-IDF with logistic regression, class-balanced.
10. The tuned v2 configuration scores worse than v1. Should we keep it?

### Progress-aware detection

11. Express 'is this stage revealed yet' as a single comparison, and define what happens when a stage is of type 'continuation' or when only the event can be identified but not the stage.
12. Design three experiments: (1) mechanism, (2) zero-shot progress-aware detection, (3) fusion of progress score and classifier score. Fixed split, no tuning on test.
13. The weight selected on validation (0.9) performs badly on test. What should we claim?

### Backend integration

14. Add a service that matches a danmaku against the 161 stages and returns the millisecond at which the video may unmask, including a sentinel for spoilers revealed in a later episode.
15. Thread `video_time_ms` and `episode_no` through the request schema and make the stage table path and the similarity floor configurable.

### Browser extension

16. The extension logs nothing. Console shows only 'coordinator started'.
17. The extension cannot tell which episode the user is watching because Bilibili URLs carry a season id. Add a mapping from ep_id to episode number that the user can paste in the options page.
18. Detection succeeds but no danmaku is blurred.
19. Why is the entire danmaku blurred rather than only the spoiling phrase?
20. One danmaku is never masked even though the match looks correct.

### Evaluation and robustness

21. Take danmaku that the system masks and that are truly spoilers, mask the clause most similar to the matched stage, and measure how much plot signal remains. Produce a sheet I can judge by hand.
22. Compute precision and recall at similarity thresholds 0.20, 0.25 and 0.30.
23. Build a label-preserving perturbation test: insert punctuation, add spaces, full-width conversion, emoji, character deletion, adjacent swap, pinyin. No retraining.
24. How should we read these numbers, and which one is the main metric?

### Writing and deliverables

25. We want the main axis to be 'with progress information vs. without', with the three systems demoted to a design discussion.
26. Two of us reviewed the labels together rather than independently. How do we describe this honestly?
27. My teammate plans to re-implement the TF-IDF baseline. Package what already exists so that we do not end up with two sets of numbers.

## Submission preparation and report review (Codex)

These entries follow the order of the subsequent conversation. MacBERT and the normalization experiment were already in the project when this conversation began.

### Checking the project and preparing the GitHub repository

28. I have added my MacBERT model and a normalization experiment to our project. Please check whether the code runs and whether the experiments work as intended. How can I put the project on GitHub and share a link with my teammates and instructor?
29. Make it a public repository.
30. Can I create the GitHub repository from the terminal and push the project directly?
31. Can I upload the project folder as it is? Which files should I leave out, and are any required files still outside the folder?
32. List the exact directories I should submit and the names of the files in each directory.
33. Use the submission list to organize all the required files and code into a folder for me.
34. Why am I unable to save the file?

### Checking and revising the experimental analysis

35. This is our experimental analysis report. Compare it with our project code and results, and identify errors or claims that are worded inaccurately.
36. Apply the corrections you identified and give me the revised experimental analysis as a Markdown file.

### Verifying the submission package

37. Check the contents of our submission package again. Are they correct?
38. Bring the four documents identified in the screenshot into agreement: the MacBERT installation instructions, the supervised-baseline handoff, the progress-aware experiment summary, and the architecture overview.
39. Does the missing story-source test file shown in the screenshot require a change? If the submission needs to be updated, please make the change in the code I will upload.
40. Check the submission package again. Is anything still missing?
41. Organize my AI-use prompts in English.
