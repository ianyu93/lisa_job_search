# Toronto job board

Filter Toronto listings from [e-Maple Canada](https://em-canada.com/?area=TO&cat=WO) and open the original posts. The site reads `site/jobs.json` and filters it in the browser. Location search uses the address, neighbourhood, or other text the post provides.

## Preview the site

```sh
python3 -m http.server 8000 --directory site
```

Open `http://localhost:8000`.

## Refresh the listings on GitHub

1. Add `TYPESAFE_JEV_API_KEY` and `OPENAI_API_KEY` as GitHub Actions repository secrets.
2. Set the GitHub Pages source to **GitHub Actions**.
3. Run the **Toronto job board** workflow to refresh or publish the site.

The workflow checks for new and updated Toronto posts at midnight and noon in Toronto. Jev votes three times per post. Luna extracts the filter fields for posts with at least two yes votes. The workflow commits `site/jobs.json` only when a new or updated offer changes it. The public JSON contains the fields used by the table and links back to the source posts.
