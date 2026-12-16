"""Publish the same result bundle for CLI and the local interface."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from .batch import write_csv
from .data import save
from .excel import write_xlsx

FILENAMES=('results.json','results.csv','results.xlsx','summary.json')


def export_results(directory,results,summary,total_started=None):
    directory=Path(directory)
    if any((directory/name).exists() for name in FILENAMES):
        raise ValueError('В папке уже есть результаты; выберите новую папку.')
    start=time.perf_counter()
    directory.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix='.batch-',dir=directory) as staging:
        stage=Path(staging)
        save(stage/'results.json',results)
        write_csv(stage/'results.csv',results)
        write_xlsx(stage/'results.xlsx',results)
        summary['export_seconds']=time.perf_counter()-start
        if total_started is not None:summary['total_seconds']=time.perf_counter()-total_started
        save(stage/'summary.json',summary)
        if any((directory/name).exists() for name in FILENAMES):
            raise ValueError('В папке появились результаты; выберите новую папку.')
        for name in FILENAMES:(stage/name).rename(directory/name)
