#!/usr/bin/env python3
"""Run the tensor guard against real MRtrix 3.0_RC3 using synthetic data only."""

import gzip
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest


APP = Path(__file__).resolve().parents[1]
METRICS = ['fa', 'md', 'ad', 'rd', 'cl', 'cp', 'cs']


def write_nifti(path, rows):
    """Write a tiny float32 NIfTI in scanner coordinates, without test dependencies."""
    volumes = len(rows[0])
    header = bytearray(352)
    struct.pack_into('<i', header, 0, 348)
    struct.pack_into('<8h', header, 40, 4, len(rows), 1, 1, volumes, 1, 1, 1)
    struct.pack_into('<2h', header, 70, 16, 32)
    struct.pack_into('<8f', header, 76, 1, 1, 1, 1, 1, 1, 1, 1)
    struct.pack_into('<3f', header, 108, 352, 1, 0)
    struct.pack_into('<h', header, 254, 1)
    struct.pack_into('<12f', header, 280, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
    header[344:348] = b'n+1\0'
    values = [row[volume] for volume in range(volumes) for row in rows]
    path.write_bytes(header + struct.pack('<{}f'.format(len(values)), *values))


def read_nifti(path):
    raw = gzip.open(str(path), 'rb').read() if str(path).endswith('.gz') else path.read_bytes()
    dimensions = struct.unpack_from('<8h', raw, 40)
    shape = dimensions[1:dimensions[0] + 1]
    datatype = struct.unpack_from('<h', raw, 70)[0]
    offset = int(struct.unpack_from('<f', raw, 108)[0])
    slope, intercept = struct.unpack_from('<2f', raw, 112)
    if slope == 0 or not math.isfinite(slope):
        slope, intercept = 1, 0
    count = 1
    for dimension in shape:
        count *= dimension
    code = {2: 'B', 16: 'f'}[datatype]
    values = struct.unpack_from('<{}{}'.format(count, code), raw, offset)
    values = [value * slope + intercept for value in values]
    return [[values[row + shape[0] * volume] for volume in range(count // shape[0])]
            for row in range(shape[0])]


def gradient_table():
    gradients = [(0, 0, 0, 0)] * 7
    golden_angle = math.pi * (3 - math.sqrt(5))
    for shell in [1000, 2000, 3000]:
        for direction in range(32):
            z = 1 - 2 * (direction + 0.5) / 32
            radius = math.sqrt(1 - z * z)
            angle = direction * golden_angle
            gradients.append((radius * math.cos(angle), radius * math.sin(angle), z, shell))
    return gradients


def signal(gradients, tensor=(0.0015, 0.0005, 0.0003)):
    return [1000 * math.exp(-b * sum(d * g * g for d, g in zip(tensor, (x, y, z))))
            for x, y, z, b in gradients]


class TensorGuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        missing = [name for name in ['dwi2tensor', 'tensor2metric', 'mrconvert', 'mrmath', 'mrcalc']
                   if not shutil.which(name)]
        if missing:
            raise RuntimeError('MRtrix commands missing from PATH: ' + ', '.join(missing))
        version = subprocess.check_output(['dwi2tensor', '-version'], universal_newlines=True)
        if '3.0_RC3' not in version:
            raise RuntimeError('These protocol regression tests require MRtrix 3.0_RC3')

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='act-tensor-test-')
        self.directory = Path(self.temporary.name)
        self.gradients = gradient_table()
        self.environment = os.environ.copy()

    def tearDown(self):
        self.temporary.cleanup()

    def command(self, args, directory=None, check=True, environment=None):
        result = subprocess.run([str(arg) for arg in args], cwd=str(directory or self.directory),
                                env=environment or self.environment, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True)
        if check and result.returncode:
            self.fail('Command failed: {}\n{}'.format(' '.join(str(arg) for arg in args), result.stdout))
        return result

    def fixture(self, rows, original=None, gradients=None):
        gradients = gradients or self.gradients
        self.rows = rows
        self.original = original or [1] * len(rows)
        write_nifti(self.directory / 'dwi.nii', rows)
        write_nifti(self.directory / 'brain.nii', [[value] for value in self.original])
        (self.directory / 'gradients.txt').write_text('\n'.join(
            ' '.join(str(value) for value in row) for row in gradients) + '\n')
        self.command(['mrconvert', 'dwi.nii', 'dwi.mif', '-grad', 'gradients.txt', '-quiet'])

    def guarded(self, ms='1', shell='', bvalues='0 1000 2000 3000', check=True):
        result = self.command(['bash', APP / 'fit_tensor.sh', 'dwi.mif', 'brain.nii', ms,
                               shell, '1', bvalues, '0,'], check=check)
        report = json.loads((self.directory / 'tensor_fit_qc.json').read_text())
        return result, report

    def output(self, name, directory=None):
        directory = directory or self.directory
        self.command(['mrconvert', name + '.mif', name + '.nii', '-strides', '1,2,3,4',
                      '-datatype', 'float32', '-force', '-quiet'], directory=directory)
        return read_nifti(directory / (name + '.nii'))

    def baseline(self, dki=True, shell=None):
        directory = self.directory / 'baseline'
        directory.mkdir()
        source = self.directory / 'dwi.mif'
        if shell:
            self.command(['dwiextract', source, 'selected.mif', '-bzero', '-shell', '0,' + shell,
                          '-quiet'], directory=directory)
            source = directory / 'selected.mif'
        args = ['dwi2tensor', source, 'dt.mif', '-mask', self.directory / 'brain.nii',
                '-bvalue_scaling', 'true' if dki else 'false', '-nthreads', '1', '-quiet']
        if dki:
            args += ['-dkt', 'dk.mif']
        self.command(args, directory=directory)
        args = ['tensor2metric', 'dt.mif', '-mask', self.directory / 'brain.nii', '-quiet', '-nthreads', '1']
        for name in METRICS:
            args += ['-adc' if name == 'md' else '-' + name, name + '.mif']
        self.command(args, directory=directory)
        return directory

    def assert_outputs(self, expected_mask, baseline, dki):
        mask = read_nifti(self.directory / 'tensor_fit_valid_mask.nii.gz')
        excluded = read_nifti(self.directory / 'tensor_fit_excluded_mask.nii.gz')
        self.assertEqual(mask, [[int(value)] for value in expected_mask])
        self.assertEqual(excluded, [[int(original and not valid)]
                                   for original, valid in zip(self.original, expected_mask)])
        for name in ['dt'] + METRICS + (['dk'] if dki else []):
            with self.subTest(output=name):
                guarded = self.output(name)
                unguarded = self.output(name, baseline)
                for row, valid in enumerate(expected_mask):
                    self.assertTrue(all(math.isfinite(value) for value in guarded[row]))
                    if valid:
                        pack = '<{}f'.format(len(guarded[row]))
                        self.assertEqual(struct.pack(pack, *guarded[row]), struct.pack(pack, *unguarded[row]))
                    else:
                        self.assertTrue(all(value == 0 for value in guarded[row]))

    def test_all_shell_dki_excludes_invalid_signals_and_preserves_valid_fits(self):
        good = signal(self.gradients)
        mixed = good[:]
        mixed[0] = -0.001
        rows = [good, signal(self.gradients, (0.0009, 0.0007, 0.0004)), mixed,
                [-0.001] * len(good), [0] * len(good)]
        for value in [float('nan'), float('inf'), -float('inf')]:
            damaged = good[:]
            damaged[20] = value
            rows.append(damaged)
        rows.append(good)
        self.fixture(rows, [1] * 8 + [0])
        baseline = self.baseline()
        _, report = self.guarded()
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['model'], 'dki')
        self.assertEqual(report['selected_volumes'], 103)
        self.assertTrue(all(count == 0 for count in report['nonfinite_output_voxels'].values()))
        self.assertEqual([report[key] for key in ['original_voxels', 'valid_voxels', 'excluded_voxels',
                                                'nonfinite_input_voxels', 'no_positive_signal_voxels']],
                         [8, 3, 5, 3, 2])
        self.assert_outputs([True] * 3 + [False] * 6, baseline, dki=True)

    def test_requested_shell_uses_only_selected_measurements(self):
        good = signal(self.gradients)
        omitted_bad = good[:]
        omitted_bad[-1] = float('nan')
        self.fixture([good, omitted_bad])
        baseline = self.baseline(dki=False, shell='1000')
        _, report = self.guarded(shell='1000')
        self.assertEqual(report['model'], 'dti')
        self.assertEqual(report['selected_volumes'], 39)
        self.assertEqual(report['valid_voxels'], 2)
        self.assertEqual(report['excluded_voxels'], 0)
        self.assertFalse((self.directory / 'dk.mif').exists())
        self.assert_outputs([True, True], baseline, dki=False)

    def test_single_shell_dti_preserves_valid_fits(self):
        gradients = [row for row in self.gradients if row[3] in [0, 1000]]
        good = signal(gradients)
        self.fixture([good, [0] * len(good)], gradients=gradients)
        baseline = self.baseline(dki=False)
        _, report = self.guarded(ms='0', bvalues='0 1000')
        self.assertEqual(report['model'], 'dti')
        self.assertEqual(report['selected_volumes'], 39)
        self.assertEqual(report['valid_voxels'], 1)
        self.assertFalse((self.directory / 'dk.mif').exists())
        self.assert_outputs([True, False], baseline, dki=False)

    def test_missing_requested_shell_falls_back_to_all_shells(self):
        self.fixture([signal(self.gradients)])
        baseline = self.baseline()
        _, report = self.guarded(shell='9999')
        self.assertEqual(report['model'], 'dki')
        self.assert_outputs([True], baseline, dki=True)

    def test_empty_valid_mask_fails_before_fitting(self):
        self.fixture([[0] * len(self.gradients), [-1] * len(self.gradients)])
        result, report = self.guarded(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(report['status'], 'empty_mask')
        self.assertEqual(report['valid_voxels'], 0)
        self.assertEqual(report['excluded_voxels'], 2)
        self.assertFalse((self.directory / 'dt.mif').exists())

    def test_nonfinite_output_is_rejected_in_scalar_and_tensor_components(self):
        for output, components in [('fa', 1), ('dt', 6), ('dk', 15)]:
            with self.subTest(output=output):
                # The fitter remains real; corrupt one output afterwards to simulate a numerical failure.
                directory = self.directory / output
                directory.mkdir()
                outer = self.directory
                self.directory = directory
                try:
                    self.fixture([signal(self.gradients)])
                    values = [0.0005] * components
                    values[-1] = float('nan')
                    write_nifti(directory / 'injected.nii', [values])
                    wrappers = directory / 'bin'
                    wrappers.mkdir()
                    command = 'tensor2metric' if output == 'fa' else 'dwi2tensor'
                    real_command = shutil.which(command)
                    wrapper = wrappers / command
                    wrapper.write_text('#!/bin/bash\nset -e\n"{}" "$@"\n'
                                       'mrconvert injected.nii {}.mif -force -quiet\n'.format(real_command, output))
                    wrapper.chmod(0o755)
                    self.environment['PATH'] = str(wrappers) + os.pathsep + os.environ['PATH']
                    result, report = self.guarded(check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(report['status'], 'nonfinite_output')
                    self.assertEqual(report['nonfinite_output_voxels'][output], 1)
                finally:
                    self.directory = outer
                    self.environment['PATH'] = os.environ['PATH']


if __name__ == '__main__':
    unittest.main(verbosity=2)
