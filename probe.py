import urllib.request as u, time
UA={'User-Agent':'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36'}
urls={"fredgraph":"https://fred.stlouisfed.org/graph/fredgraph.csv?id=CFNAI",
"fredapi":"https://api.stlouisfed.org/fred/series?series_id=GNPCA&api_key=abcdefghijklmnopqrstuvwxyz123456",
"bls":"https://api.bls.gov/publicAPI/v2/timeseries/data/CUSR0000SA0",
"treasury":"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv",
"fed_h15":"https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&series=bf17364827e38702b42a58cf8eaa3f78&lastobs=5&from=&to=&filetype=csv&label=include&layout=seriescolumn",
"ebp":"https://www.federalreserve.gov/econres/notes/feds-notes/ebp_csv.csv",
"hlw":"https://www.newyorkfed.org/medialibrary/media/research/economists/williams/data/Holston_Laubach_Williams_current_estimates.xlsx",
"dbnomics":"https://api.db.nomics.world/v22/series/FED/H15?limit=1"}
for k,v in urls.items():
  t=time.time()
  try:
    r=u.urlopen(u.Request(v,headers=UA),timeout=40); b=r.read(); print(k,r.status,len(b),b[:120])
  except Exception as e: print(k,"ERR",repr(e)[:150])
  print("  %.1fs"%(time.time()-t))
