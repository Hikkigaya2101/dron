#!/usr/bin/env python3
"""
Telit Module AT#CSURV Command Parser
"""

import serial
import time
import re
import sys
from typing import Dict, List, Optional
import psycopg2
from psycopg2 import sql
from datetime import datetime
from typing import Dict, List, Optional

def get_connection():
    """Establish database connection for GSM data"""
    return psycopg2.connect(
        host="localhost",
        database="default",
        user="admin",
        password="password",
        port="15432"
    )

def insert_gsm_cell(cell_data: Dict):
    """Insert or update a GSM cell measurement"""
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        query = """
        INSERT INTO gsm (arfcn, bsic, rxlev, ber, f_mod, mcc, mnc, lac, cell_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (mcc, mnc, lac, cell_id)
        DO UPDATE SET
            arfcn = EXCLUDED.arfcn,
            bsic = EXCLUDED.bsic,
            rxlev = EXCLUDED.rxlev,
            ber = EXCLUDED.ber,
            f_mod = EXCLUDED.f_mod,
            updated_at = CURRENT_TIMESTAMP
        RETURNING id
        """
        
        cur.execute(query, (
            cell_data['arfcn'],
            cell_data['bsic'],
            cell_data['rxlev'],
            cell_data['ber'],
            cell_data['f_mod'],
            cell_data['mcc'],
            cell_data['mnc'],
            cell_data['lac'],
            cell_data['cell_id']
        ))
        
        record_id = cur.fetchone()[0]
        conn.commit()
        
        print(f"GSM cell data processed successfully with ID: {record_id}")
        return record_id
        
    except Exception as e:
        print(f"Error processing GSM cell data: {e}")
        if conn:
            conn.rollback()
        return None
    finally:
        if conn:
            cur.close()
            conn.close()

def batch_insert_gsm(cells_list: List[Dict]):
    """Insert multiple GSM cell measurements"""
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()

        # Record the timestamp before starting the batch to identify unchanged rows
        start_time = datetime.now()

        query = """
        INSERT INTO gsm (arfcn, bsic, rxlev, ber, f_mod, mcc, mnc, lac, cell_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (arfcn)
        DO UPDATE SET
            rxlev = EXCLUDED.rxlev,
            updated_at = CURRENT_TIMESTAMP
        """

        # Prepare data for batch insert
        data_tuples = [
            (
                cell['arfcn'],
                cell['bsic'],
                cell['rxlev'],
                cell['ber'],
                cell['f_mod'],
                cell['mcc'],
                cell['mnc'],
                cell['lac'],
                cell['cell_id']
            ) for cell in cells_list['networks']
        ]

        cur.executemany(query, data_tuples)

        # Delete rows that were not inserted or updated in this batch
        delete_query = """
        DELETE FROM gsm WHERE updated_at < %s
        """
        cur.execute(delete_query, (start_time,))
        deleted_count = cur.rowcount

        conn.commit()

        print(f"Successfully processed {len(cells_list['networks'])} GSM cell records")
        print(f"Deleted {deleted_count} outdated GSM records")

    except Exception as e:
        print(f"Error batch processing GSM cells: {e}")
        if conn:
            conn.rollback()
    finally:
        if conn:
            cur.close()
            conn.close()

def get_cell_by_identifier(mcc: int, mnc: int, lac: int, cell_id: int) -> Optional[Dict]:
    """Retrieve a specific cell by its identifiers"""
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        
        query = """
        SELECT arfcn, bsic, rxlev, ber, f_mod, mcc, mnc, lac, cell_id, created_at, updated_at
        FROM gsm
        WHERE mcc = %s AND mnc = %s AND lac = %s AND cell_id = %s
        """

        cur.execute(query, (mcc, mnc, lac, cell_id))
        result = cur.fetchone()

        if result:
            return {
                'arfcn': result[0],
                'bsic': result[1],
                'rxlev': result[2],
                'ber': result[3],
                'f_mod': result[4],
                'mcc': result[5],
                'mnc': result[6],
                'lac': result[7],
                'cell_id': result[8],
                'created_at': result[9],
                'updated_at': result[10]
            }
        return None
        
    except Exception as e:
        print(f"Error retrieving cell data: {e}")
        return None
    finally:
        if conn:
            cur.close()
            conn.close()

class TelitCSURVParser:
    def __init__(self, port: str = '/dev/ttyUSB0', baudrate: int = 115200, timeout: int = 5):
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self.ser = None
        
    def add_f_mod(self, data_item):
        if 0 <= data_item['arfcn'] <= 124:
            data_item["f_mod"] = (890000000 + 200000 * data_item['arfcn']) + 45000000
        if 512 <= data_item['arfcn'] <= 885:
            data_item["f_mod"] = (1710200000 + 200000 * (data_item['arfcn'] - 512)) + 95000000
        if 975 <= data_item['arfcn'] <= 1023:
            data_item["f_mod"] = (890000000 + 200000 * (data_item['arfcn'] - 1024)) + 45000000
    
    def connect(self) -> bool:
        """Connect to the Telit module"""
        try:
            self.ser = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=self.timeout,
                bytesize=serial.EIGHTBITS,
                parity=serial.PARITY_NONE,
                stopbits=serial.STOPBITS_ONE,
                rtscts=False,
                dsrdtr=False
            )
            print(f"Connected to {self.port} at {self.baudrate} baud")
            return True
        except serial.SerialException as e:
            print(f"Error connecting to {self.port}: {e}")
            return False
    
    def send_at_command(self, command: str, wait_time: float = 2.0) -> List[str]:
        """Send AT command and return response"""
        if not self.ser or not self.ser.is_open:
            print("Not connected to module")
            return []
        
        try:
            # Clear buffer
            self.ser.reset_input_buffer()
            
            # Send command
            cmd = f"{command}\r\n"
            self.ser.write(cmd.encode('utf-8'))
            print(f"Sent: {command}")
            
            # Wait for response
            time.sleep(wait_time)
            
            # Read response
            response = []
            while self.ser.in_waiting > 0:
                line = self.ser.readline().decode('utf-8', errors='ignore').strip()
                if line:
                    response.append(line)
            
            return response
            
        except Exception as e:
            print(f"Error sending command: {e}")
            return []
    
    def parse_csurv_response(self, response_lines: List[str]) -> Dict:
        """
        Parse AT#CSURV response
        Expected format varies by module, but typically contains network survey info
        """
        parsed_data = {
            'raw_response': response_lines,
            'networks': [],
            'error': None,
            'success': False
        }
        for line in response_lines:
            line = line.strip()
            
            # Skip empty lines and command echo
            if not line or line == "AT#CSURV" or line.startswith("AT#"):
                continue
                
            # Check for OK
            if line == "OK":
                parsed_data['success'] = True
                continue
                
            # Check for ERROR
            if line == "ERROR" or "CME ERROR" in line:
                parsed_data['error'] = line
                continue
            
            # Parse CSURV response lines
            # Typical format: #CSURV: <mode>,<MCC>,<MNC>,<channel>,<rxlev>,<cell_id>,<bsic>...
            if re.search(r"arfcn:\s*(\d+)\s*bsic:\s*(\d+)\s*rxLev:\s*(-?\d+)", line, re.IGNORECASE):
                parsed_data['success'] = True
                self._parse_csurv_line(line, parsed_data)
                
        for data_item in parsed_data['networks']:
            self.add_f_mod(data_item)
        
        return parsed_data
    
    def _parse_csurv_line(self, line: str, parsed_data: Dict):
        """Parse individual CSURV response line"""
        try:

            pattern = r"arfcn:\s*(?P<arfcn>\d+)\s+bsic:\s*(?P<bsic>\d+)\s+rxLev:\s*(?P<rxlev>-?\d+)\s+ber:\s*(?P<ber>[\d\.]+)\s+mcc:\s*(?P<mcc>\d+)\s+mnc:\s*(?P<mnc>\d+)\s+lac:\s*(?P<lac>\d+)\s+cellId:\s*(?P<cell_id>\d+)"
            match = re.search(pattern, line)
            result = match.groupdict()
            
            converted_result = {}
            for key, value in result.items():
                if key == 'ber':
                    converted_result[key] = float(value)
                else:
                    converted_result[key] = int(value)
                        
            parsed_data['networks'].append(converted_result)
                
        except Exception as e:
            print(f"Error parsing CSURV line: {e}")
    
    def run_csurv_survey(self) -> Dict:
        """Run network survey using AT#CSURV command"""
        print(f"Starting network survey...")
        
        survey_cmd = f"AT#CSURV"
        response = self.send_at_command(survey_cmd, 20)
        
        arfcn_lines = self.get_arfcn_lines(response)
        # Parse response
        parsed = self.parse_csurv_response(arfcn_lines)
        
        return parsed
    
    def get_arfcn_lines(self, lines):
        # lines = output_text.strip().split('\n')
        joined_lines = []
        current_line = ""
        
        for line in lines:
            line = line.strip()
            if (not line) or line.startswith("Network survey") or line.startswith("OK") or line.startswith("AT#CSURV"):
                continue
                
            # Check if this line starts a new arfcn entry
            if line.startswith('arfcn:'):
                # If we have a current line being built, save it first
                if current_line:
                    joined_lines.append(current_line)
                # Start a new current line
                current_line = line
            else:
                # This is a continuation line, append to current line
                current_line += line
        
        # Don't forget to add the last line
        if current_line:
            joined_lines.append(current_line)
        
        return joined_lines
    
    def display_survey_results(self, results: Dict):
        """Display parsed survey results in readable format"""
        print("\n" + "="*60)
        print("NETWORK SURVEY RESULTS")
        print("="*60)
        
        if results['error']:
            print(f"Error: {results['error']}")
            return
            
        if not results['success']:
            print("Survey failed or no data received")
            return
            
        networks = results['networks']
        if not networks:
            print("No networks found in survey")
            return
            
        print(f"Found {len(networks)} network(s):\n")
        
        for i, net in enumerate(networks, 1):
            print(f"Network #{i}:")
            print(f"  Mode:      {net.get('mode', 'N/A')}")
            print(f"  MCC:       {net.get('mcc', 'N/A')}")
            print(f"  MNC:       {net.get('mnc', 'N/A')}")
            print(f"  Channel:   {net.get('channel', 'N/A')}")
            print(f"  Rx Level:  {net.get('rxlev', 'N/A')} dBm")
            print(f"  Cell ID:   {net.get('cell_id', 'N/A')}")
            print(f"  BSIC:      {net.get('bsic', 'N/A')}")
            if net.get('c1'):
                print(f"  C1 Param:  {net.get('c1', 'N/A')}")
            if net.get('c2'):
                print(f"  C2 Param:  {net.get('c2', 'N/A')}")
            print("-" * 40)
    
    def close(self):
        """Close serial connection"""
        if self.ser and self.ser.is_open:
            self.ser.close()
            print("Serial connection closed")

def main():
    """Main function to run CSURV survey"""
    # Configuration - adjust for your setup
    SERIAL_PORT = '/dev/ttyUSB0'  # Change to your actual port
    BAUD_RATE = 115200
    # SURVEY_TIME = 15  # seconds
    
    # Create parser instance
    parser = TelitCSURVParser(port=SERIAL_PORT, baudrate=BAUD_RATE)
    
    try:
        # Connect to module
        if not parser.connect():
            sys.exit(1)
        
        # Test basic communication
        print("Testing module communication...")
        response = parser.send_at_command("AT")
        print("AT Response:", response)
        
        # Get module info
        print("\nGetting module information...")
        info_commands = ["ATI", "AT+CGMM", "AT+CGMR"]
        for cmd in info_commands:
            response = parser.send_at_command(cmd)
            
            print(f"{cmd} Response:", response)
        
        # Run network survey
        print(f"\nRunning AT#CSURV survey...")
        results = parser.run_csurv_survey()
        

        batch_insert_gsm(results)
        
        # Display results
        parser.display_survey_results(results)
        
        # Save raw response to file
        with open('telit_csurv_results.txt', 'w') as f:
            f.write("Raw AT#CSURV response:\n")
            for line in results.get('raw_response', []):
                f.write(line + '\n')
        print(f"\nRaw response saved to 'telit_csurv_results.txt'")
        
    except KeyboardInterrupt:
        print("\nSurvey interrupted by user")
    except Exception as e:
        print(f"Unexpected error: {e}")
    finally:
        parser.close()

if __name__ == "__main__":
    main()

if __name__ == "__main__":
    main()
