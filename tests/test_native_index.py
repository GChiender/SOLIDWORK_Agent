"""One synthetic product file can describe several installed occurrences."""
import unittest
from test_quality_graph import occurrence_example, inspect, rejected


def source_index():
    p=occurrence_example()
    s=p['structure']
    s['native_index']=dict(revision='unit',model='sample',root_product='fixture',export_sha256='a'*64,
        tree_sha256='d'*64,assembly=dict(path='Release/fixture.SLDASM',bytes=200,git_blob='7'*40),
        parts=[dict(path='Release/Purchased/actuator.SLDPRT',bytes=100,git_blob='6'*40,
                    product='actuator',occurrences=2)])
    return p

class NativeIndex(unittest.TestCase):
    def test_one_native_file_many_occurrences(self):
        result = inspect(source_index())
        self.assertEqual(result['product_files_compared'], 1)
        self.assertEqual(result['installed_occurrences'], 2)
        self.assertFalse(result['native_reopen_verified'])

    def test_exchange_and_inventory_disagreements(self):
        for fault in ('missing','wrong_extension','model','rev','bad_source','lock','unknown','duplicate',
                      'instance_count','external','redirect','double_root','drive','case','source_sha','zero_bytes'):
            with self.subTest(fault=fault):
                p=source_index();d=p['structure']['native_index'];f=d['parts'][0]
                if fault=='missing':d['parts']=[]
                if fault=='wrong_extension':f['path']='Release/actuator.SLDASM'
                if fault=='model':d['model']='other-model'
                if fault=='rev':d['revision']='yesterday'
                if fault=='bad_source':d['tree_sha256']=''
                if fault=='lock':f['path']='Release/~$actuator.SLDPRT'
                if fault=='unknown':f['product']='actuator-P'
                if fault=='duplicate':d['parts'].append(dict(f))
                if fault=='instance_count':f['occurrences']=3
                if fault=='external':f['path']='/Release/actuator.SLDPRT'
                if fault=='redirect':f['path']='Release/../actuator.SLDPRT'
                if fault=='double_root':d['root_product']='other'
                if fault=='drive':p['drive_claim']=True
                if fault=='case':d['assembly']['path']='Release/lock.SLDASM'
                if fault=='source_sha':d['export_sha256']='1'*64
                if fault=='zero_bytes':f['bytes']=0
                rejected(self, p, 'source' if fault == 'drive' else 'structure')
