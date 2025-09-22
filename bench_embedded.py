import argparse
import time
import os, json, sys, signal, pathlib
import serial
CWD = pathlib.Path(__file__).absolute().parent

CATEGORIES = {'cat1': '128', 'cat3': '192', 'cat5': '256'}
BASE_FIELDS = {'gf2': '1', 'gf16': '4', 'gf256': '8'}
TRADE_OFFS = {'short': '1', 'fast': '0'}
VARIANTS = {'r3': '3', 'r5': '5'}

# Utility to execute command
def run_command(command, cwd = "./", shell=False):
    import subprocess 
    if shell:
        process = subprocess.Popen(command, cwd=cwd, shell=shell,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )    
    else:
        process = subprocess.Popen(command.split(), cwd=cwd,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    stdout, stderr = process.communicate()
    stdout = stdout.decode('utf8') if stdout is not None else None
    stderr = stderr.decode('utf8') if stdout is not None else None
    return stdout, stderr


# List all choices
choices_scheme_sets = ['all']
choices_schemes = []
for cat in CATEGORIES:
    choices_scheme_sets.append(f'{cat}')
    for field in BASE_FIELDS:
        choices_scheme_sets.append(f'{cat}_{field}')
        for tradeoff in TRADE_OFFS:
            choices_scheme_sets.append(f'{cat}_{field}_{tradeoff}')
            for variant in VARIANTS:
                choices_scheme_sets.append(f'{cat}_{field}_{tradeoff}_{variant}')
                choices_schemes.append(f'{cat}_{field}_{tradeoff}_{variant}')

def get_schemes(schemes_arg, *args, **kwargs):
    schemes = []
    include_all = ('all' in schemes_arg)
    for cat in CATEGORIES:
        include_cat = (f'{cat}' in schemes_arg)
        for field in BASE_FIELDS:
            include_field = (f'{cat}_{field}' in schemes_arg)
            for tradeoff in TRADE_OFFS:
                include_tradeoff = (f'{cat}_{field}_{tradeoff}' in schemes_arg)
                for variant in VARIANTS:
                    include_variant = (f'{cat}_{field}_{tradeoff}_{variant}' in schemes_arg)
                    include_scheme = include_all or include_cat or include_field or include_tradeoff or include_variant
                    if include_scheme:
                        schemes.append(f'{cat}_{field}_{tradeoff}_{variant}')
    return schemes

def get_info(lines, regex_str):
    import re
    lines = lines if type(lines) is list else lines.split('\n')
    regex = re.compile(regex_str)
    for line in lines:
        res = regex.fullmatch(line)
        if res: 
            values = []
            for v in res.groups():
                if v is None: 
                    values.append('')
                    continue 
                try:
                    # Test if integer
                    values.append(int(v))
                except ValueError: 
                    try:
                        # Test if decimal
                        values.append(float(v))
                    except ValueError:
                        # So, it is a string
                        values.append(v)
            if len(values) == 1:
                return values[0]
            else:
                return tuple(values)
    raise ValueError('This regex does not match with any line.')

def get_bench_info(stdout, path_info="", compilation_info=""):
        stdout = stdout.decode("latin-1")
        stdout = stdout.replace('\r', '')
        nb_experiments = 1
        # check that the score is maximal
        data = {
            'path': path_info,
            'name':             get_info(stdout, r'\[API\] Algo Name: (.+)'),
            'version':          get_info(stdout, r'\[API\] Algo Version: (.+)'),
            'instruction_sets': get_info(stdout, r'Instruction Sets:\s*(\S.+)?'),
            'compilation'     : compilation_info,
            'debug':            get_info(stdout, r'Debug: (.+)'),
            'correctness':      get_info(stdout, r'Correctness: (.+)/{}'.format(nb_experiments)),
            'keygen': get_info(stdout, r' - Key Gen: (.+) ms \(std=(.+)\)'),
            'sign':   get_info(stdout, r' - Sign:    (.+) ms \(std=(.+)\)'),
            'verif':  get_info(stdout, r' - Verify:  (.+) ms \(std=(.+)\)'),
            'pk_size':      get_info(stdout, r' - PK size: (.+) B'),
            'sk_size':      get_info(stdout, r' - SK size: (.+) B'),
            'sig_size_max': get_info(stdout, r' - Signature size \(MAX\): (.+) B'),
            'sig_size':     get_info(stdout, r' - Signature size: (.+) B \(std=(.+)\)'),
            'keygen_mem_stack_usage': get_info(stdout, r'crypto_sign_keypair.*, stack usage = (.+) bytes, global .*'),
            'keygen_mem_global_usage': get_info(stdout, r'crypto_sign_keypair.*, global tables usage = (.+) bytes, .*'),
            'keygen_mem_alloc_usage': get_info(stdout, r'.*Malloc stats crypto_sign_keypair: Peak Usage is (.+) bytes.*'),
            'sign_mem_stack_usage': get_info(stdout, r'crypto_sign\s.*, stack usage = (.+) bytes, global .*'),
            'sign_mem_global_usage': get_info(stdout, r'crypto_sign\s.*, global tables usage = (.+) bytes, .*'),
            'sign_mem_alloc_usage': get_info(stdout, r'.*Malloc stats crypto_sign: Peak Usage is (.+) bytes.*'),
            'verif_mem_stack_usage': get_info(stdout, r'crypto_sign_open\s.*, stack usage = (.+) bytes, global .*'),
            'verif_mem_global_usage': get_info(stdout, r'crypto_sign_open\s.*, global tables usage = (.+) bytes, .*'),
            'verif_mem_alloc_usage': get_info(stdout, r'.*Malloc stats crypto_sign_open: Peak Usage is (.+) bytes.*'),
            'PoW_iterations': get_info(stdout, r'.*PoW number of iterations: (.+)'),
            'timestamp' : time.time(),
            'raw_data' : stdout,
        }
        try:
            keygen_cycles = get_info(stdout, r' - Key Gen: (.+) cycles')
            sign_cycles = get_info(stdout, r' - Sign:    (.+) cycles')
            verif_cycles = get_info(stdout, r' - Verify:  (.+) cycles')
            data['keygen_cycles'] = keygen_cycles
            data['sign_cycles'] = sign_cycles
            data['verif_cycles'] = verif_cycles
            # Try to extract the detailed elements
            blc_commit_dict = {
                'total' : 'BLC.Commit',
                'expand_trees' : r'\[BLC.Commit\] Expand Trees',
                'seed_commit' : r'\[BLC.Commit\] Seed Commit',
                'prg' : r'\[BLC.Commit\] PRG',
                'xof' : r'\[BLC.Commit\] XOF',
                'arithm' : r'\[BLC.Commit\] Arithm',
            }       
            piop_compute_dict = {
                'total' : 'PIOP.Compute',
                'expand_mq' : r'\[PIOP.Compute\] ExpandMQ',
                'expand_batching_mat' : r'\[PIOP.Compute\] Expand Batching Mat',
                'matrix_mult_ext' : r'\[PIOP.Compute\] Matrix Mul Ext',
                'compute_t1' : r'\[PIOP.Compute\] Compute t1',
                'compute_p_zi' : r'\[PIOP.Compute\] Compute P_zi',
                'batch_and_mask' : r'\[PIOP.Compute\] Batch and Mask',
            }
            sample_challenge_dict = {
                'total' : 'Sample Challenge',
            }
            blc_open_dict = {
                'total' : 'BLC.Open',
            }
            for d in blc_commit_dict:
                data['detailed_' + 'blc_commit_' + d] = (float(get_info(stdout, r'.*- %s: (.+) cycles\)' % blc_commit_dict[d]).split("ms")[0]), float(get_info(stdout, r'.*- %s: (.+) cycles\)' % blc_commit_dict[d]).split("(")[1]))
            for d in piop_compute_dict:
                data['detailed_' + 'piop_compute_' + d] = (float(get_info(stdout, r'.*- %s: (.+) cycles\)' % piop_compute_dict[d]).split("ms")[0]), float(get_info(stdout, r'.*- %s: (.+) cycles\)' % piop_compute_dict[d]).split("(")[1]))
            for d in sample_challenge_dict:
                data['detailed_' + 'sample_challenge_' + d] = (float(get_info(stdout, r'.*- %s: (.+) cycles\)' % sample_challenge_dict[d]).split("ms")[0]), float(get_info(stdout, r'.*- %s: (.+) cycles\)' % sample_challenge_dict[d]).split("(")[1]))
            for d in blc_open_dict:
                data['detailed_' + 'blc_open_' + d] = (float(get_info(stdout, r'.*- %s: (.+) cycles\)' % blc_open_dict[d]).split("ms")[0]), float(get_info(stdout, r'.*- %s: (.+) cycles\)' % blc_open_dict[d]).split("(")[1]))
        except ValueError:
            pass
        return data

# Define the argument parsing
parser = argparse.ArgumentParser()
subparsers = parser.add_subparsers(dest='command', help='sub-command help')
parser_compile = subparsers.add_parser('bench', help='bench scheme')
parser_compile.add_argument('schemes', nargs='+', choices=choices_scheme_sets, help='schemes to compile and bench')
parser_compile.add_argument('--verbose', action='store_true', dest='b_verbose', help='Activate verbose output')
parser_compile.add_argument('--compile-only', action='store_true', dest='b_compile_only', help='Compile only')
parser_compile.add_argument('-b', '--board', dest='b_board', default='nucleol4r5zi', help='Specify the board: either nucleol4r5zi or stm32discovery  (default is nucleol4r5zi)')
parser_compile.add_argument('-c', '--conf-file', dest='b_conf_file', help='The configuration file to be used')
parser_compile.add_argument('-o', '--output-folder', dest='b_to_conf_folder', help='Folder where the json files will be produced')
parser_compile.add_argument('-s', '--serial', dest='b_serial', default='/dev/ttyACM0', help='Specify the serial (e.g. /dev/ttyUSB1, default is /dev/ttyACM0)')
parser_compile.add_argument('--baud-rate', dest='b_baudrate', type=int, default=38400, help='Specify the serial baudrate (default is 38400)')
parser_compile.add_argument('--erase', action='store_true', dest='b_erase', help='Erase already existing output')


arguments = parser.parse_args()

def signal_handler(sig, frame):
    print('You pressed Ctrl+C! Exiting')
    sys.exit(0)
# Register the signal handler
signal.signal(signal.SIGINT, signal_handler)

b_compile_only = arguments.b_compile_only

b_board = arguments.b_board
if b_board != 'nucleol4r5zi' and b_board != 'stm32discovery' and b_board != 'leia':
    print("Error: unknown target board %s" % b_board)
    sys.exit(-1)
b_to_conf_folder = arguments.b_to_conf_folder
if b_to_conf_folder is not None:
    if not os.path.isdir(b_to_conf_folder):
        print("Error: folders %s does not exist, please create it ..." % b_to_conf_folder)
        sys.exit(-1)
else:
    b_to_conf_folder = "./"

# Extract the configurations to test
b_conf_file = arguments.b_conf_file
if b_conf_file is not None:
    try:
        with open(arguments.b_conf_file, 'r') as _file:
            conf_data = json.loads(_file.read())
    except:
        print("Error: cannot parse provided configuration file %s" % b_conf_file)
        sys.exit(-1)
else:
    # Default
    conf_data = [{"name": "default", "conf": ""}]

def open_serial():
    # Handle the serial
    b_serial = arguments.b_serial
    b_baudrate = arguments.b_baudrate
    try:
        ser = serial.Serial(
                    port=b_serial,
                    baudrate=b_baudrate,
                    parity=serial.PARITY_ODD,
                    stopbits=serial.STOPBITS_TWO,
                    bytesize=serial.SEVENBITS,
                )
    except:
        print(f"Error: error when opening serial {b_serial}:{b_baudrate} ...")
        sys.exit(-1)
    return ser

def collect_serial_data(ser):
    # Monitor serial and collect bench data
    if not ser.isOpen():
        print("Error: serial is not opened ...")
        sys.exit(-1)
    serial_output = b""
    # Send 'g' to launch
    print("[+] Serial 'GO'")
    # Try to get the first elements to see if everything is OK
    trials = 0
    while True:
        ser.write(b'g')
        ser.timeout = 5
        serial_output += ser.read(100)
        trials += 1
        if b"Algo Name:" not in serial_output:
            if trials >= 5:
                print("Error: the board seems stuck ...")
                print("\t" + serial_output.decode("latin-1"))
                sys.exit(-1)
            else:
                print("[+] Maybe missed the 'g', trying again ...")
        else:
            print("[+] Finally found the 'g', let's go!")
            break
    # Get the rest
    ser.timeout = 3000
    serial_output += ser.read_until(expected=b"END SERIAL COM")
    if b"END SERIAL COM" not in serial_output:
        print("Error: serial timeout, something went wrong ...")
        print("\t" + serial_output.decode("latin-1"))
        sys.exit(-1)
    return serial_output

if arguments.command == 'bench':
    # Get schemes
    schemes = get_schemes(arguments.schemes)
    # Now for each conf, and each scheme, do the job
    for conf in conf_data:
        name = conf["name"]
        config = conf["conf"]
        # Open json file
        stats_file_name = pathlib.Path(b_to_conf_folder).joinpath('%s.json' % name)
        if not arguments.b_erase:
            try:
                read = open(stats_file_name, 'r').read()
            except:
                read = ""
            # Append when not erasing results
            stats_file = open(stats_file_name, 'a')
            if "[" not in read:
                stats_file.write("[")
        else:
            stats_file = open(stats_file_name, 'w')
            stats_file.write("[")
        n_schemes = len(schemes)
        i = 0
        skipped = 0
        for scheme in schemes:
            i += 1
            # Compile
            label = scheme.replace('_', '-')
            # Check if 
            if not arguments.b_erase:
                found = False
                try:
                    # If stats file already exists, check
                    check_file = open(stats_file_name, 'r').read()
                    if scheme.replace('_', '-').replace('cat', 'L') in check_file:
                        found = True
                except:
                    pass
                if found:
                    print(f"[+] Skipping {label} for {name} as already found ...")
                    skipped += 1
                    continue
            print(f'[+] Compiling {label} for {name} with configuration \"{config}\"')
            if arguments.b_verbose:
                print(f'make distclean && BOARD={b_board} MQOM2_VARIANT={label} {config} make firmware')
            stdout, stderr = run_command(f'make distclean && BOARD={b_board} MQOM2_VARIANT={label} {config} make firmware', shell=True)
            assert (not stderr), stderr
            if arguments.b_verbose:
                print(stdout)
            if b_compile_only:
                print(f"[+] Compilation only asked, skipping flashing and bench ...")
            else:
                print(f"[+] Flashing firmware for {label}, {name} with configuration \"{config}\"")
                # Flash
                stdout, stderr = run_command(f'BOARD={b_board} make flash && BOARD={b_board} make flash', shell=True)
                if arguments.b_verbose:
                    print(stdout)
                ser = open_serial()
                print("[+] Serial comm OK, waiting to finish ...")
                serial_output = collect_serial_data(ser)
                print("[+] Got data from serial comm: parsing to json")
                # Parse into json
                data = get_bench_info(serial_output, path_info=name, compilation_info=config)
                assert data['correctness'] == 1, (data['correctness'], 1)
                #
                stats_file.write(json.dumps(data))
                if i < len(schemes):
                    stats_file.write(',')
                # Flush and sync data in file
                stats_file.flush()
        if skipped != len(schemes):
            stats_file.write("]")
            print('Stats written in stats file %s' % stats_file_name)
        stats_file.close()
